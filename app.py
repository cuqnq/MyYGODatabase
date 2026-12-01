import requests

from flask import Flask, request, jsonify
from flask_cors import CORS
from ReadingCards import get_all_cards
from UpdatingCards import update_quantity, change_quantity
from YGOPROtranslator import fetch_ygocard, translate_card
from AddingCard import add_card

app = Flask(__name__)
CORS(app)  # allows the React dev server (different port) to call this API

#Read Route
@app.route("/api/collection", methods=["GET"])
def get_collection():
    cards = get_all_cards()
    return jsonify(cards)



''' Run this function for PATCH requests to /api/collection/<number>.
    <int:id> grabs the number from the URL as an integer.
    Example URL: http://localhost:3450/api/collection/5'''

@app.route("/api/collection/<int:id>", methods=["PATCH"])
def modify_quantity(id):

    #1. Turns the JSON body React sent into a dictionary: {"quantity": 4}
    # silent=True returns None (instead of crashing) if the body isn't valid JSON
    cardData = request.get_json(silent=True)

    #2. Pulls the new quantity from the dictionary (KeyError if it's missing)
    if cardData is None or "quantity" not in cardData:
        # stop early with 400 if the body is missing or has no "quantity"
        return jsonify({"error": "Quantity key is not found."}), 400

    newQuantity = cardData["quantity"]

    # Guard clause: quantity must be a whole number, 0 or higher
    # isinstance(x, int) asks "is x a whole number?" ("4", 4.5 and "abc" all fail).
    # bool is excluded because Python treats True/False as 1/0, so JSON true would sneak through.
    if not isinstance(newQuantity, int) or isinstance(newQuantity, bool) or newQuantity < 1:
        return jsonify({"error": "Quantity must be a whole number, 0 or higher."}), 400

    #3. Update the card in database(Postgres). Returns the updated card or None.
    newCardData = update_quantity(id, newQuantity)

    #4. stop early with 404 if no card has that id
    if newCardData is None:
        return jsonify({"error": f"Card {id} was not found."}), 404

    #5. Turns the card back into JSON and sends it back to React.
    return jsonify(newCardData)



@app.route("/api/collection/<int:id>/change", methods=["PATCH"])
def add_or_remove_copies(id):
    #1. Turn the JSON body into a dictionary, e.g. {"change": -2}
    requestData = request.get_json(silent=True)

    #2. Guard: stop with 400 if the body is missing or has no "change"
    if requestData is None or "change" not in requestData:
        return jsonify({"error": "Request body must include 'change'."}), 400

    change = requestData["change"]

    #3. Guard: change must be a whole number (not a bool) and not 0.
    # Negative numbers are allowed here: they mean "remove copies".
    if not isinstance(change, int) or isinstance(change, bool) or change == 0:
        return jsonify({"error": "Change must be a whole number other than 0."}), 400

    #4. Add or remove copies in Postgres (deletes the card if it hits 0)
    result = change_quantity(id, change)

    #5. Guard: stop with 404 if the card doesn't exist or there aren't enough copies
    if result is None:
        return jsonify({"error": f"Card {id} not found or not enough copies."}), 404

    #6. Send back {"id", "quantity", "deleted"} so React knows what happened
    return jsonify(result)



#POST /api/collection: Adds a card or upserts an existing card within the database
#React sends only the user's choices (card_name, set_code, rarity, quantity)
#Flask retrieves the rest of the information from YGOPRODeck
@app.route("/api/collection", methods=["POST"])
def add_new_card():
    requestData = request.get_json(silent=True)

    #Guard Clause 1: No body or the body isn't JSON
    if requestData is None:
        return jsonify({"error": "Request body must be JSON."}), 400

    #Guard Clause 2: card_name, set_code, and rarity must each have text that isn't blank.
    #requestData.get(field) gives None if the field is missing. None isn't a string, so isinstance catches it.
    #.strip() clear spaces so " " counds as blank.
    for field in ["card_name", "set_code", "rarity"]:
        value = requestData.get(field)
        if not isinstance(value, str) or value.strip() == "":
            return jsonify({"error": f"Request body must include '{field}'."}), 400

    #Guard Clause 3: Quantity must be a whole number, 1 or higher. Rejected if:
    # > it isn't a whole number ("2", 1.5, missing),
    # > it's True/False (Python counts True as 1),
    # > or it's less than 1 (0, -3).
    quantity = requestData.get("quantity")
    if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity < 1:
        return jsonify({"error": "Quantity must be a whole number, 1 or higher."}), 400

    # ---------- LOOK THE CARD UP ON YGOPRODECK ----------
    # try/except: if YGOPRODeck can't be reached (no internet, school Wi-Fi, site down),
    # requests raises an error. Catch it and send a clear message instead of a generic 500.
    # 502 means "a server I depend on failed."
    try:
        api_card = fetch_ygocard(requestData["card_name"])
    except requests.RequestException:
        return jsonify({"error": "Couldn't reach YGOPRODeck. Check your internet connection and try again."}), 502

    # No card with that name (ex: a typo). 404 means "not found."
    if api_card is None:
        return jsonify({"error": f"'{requestData['card_name']}' was not found on YGOPRODeck."}), 404

    #---------- TRANSLATE: YGOPRODeck's data -> our columns ----------
    #card_data is a dictionary whose keys match add_card()'s parameters (card_name, is_link, attack, ...)
    card_data = translate_card(api_card, requestData["set_code"], requestData["rarity"], quantity)

    #Optional choices from the user. If React leaves them out, they default to False (normal version).
    #"is True" makes sure only a real true/false counts (ex: the text "yes" becomes False).
    card_data["alternative_art"] = requestData.get("alternative_art", False) is True
    card_data["overframe"] = requestData.get("overframe", False) is True

    #---------- SAVE ----------
    #**card_data spreads the dictionary out into name=value arguments
    # ex: add_card(card_name="Solemn Strike", set_code="RA02-EN079", rarity="Ultra Rare", ...)
    #The upsert inside add_card() raises the quantity if this printing is already owned.
    new_id = add_card(**card_data)

    #add_card() returns None if the database rejected the save
    #Without this, React would get "201 Created" even though nothing was saved.
    if new_id is None:
        return jsonify({"error": "Couldn't save the card to the database."}), 500

    #---------- RESPOND ----------
    #201 = "Created"
    #React will refresh the whole collection afterwards, so this just confirms what was saved.
    return jsonify({
        "id": new_id,
        "card_name": card_data["card_name"],
        "set_code": card_data["set_code"],
        "rarity": card_data["rarity"],
        "added": quantity,
    }), 201


if __name__ == "__main__":
    app.run(debug=True, port=5000)