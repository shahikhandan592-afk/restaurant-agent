# Restaurant WhatsApp Order Agent - v1
# Uses Meta's WhatsApp Cloud API. Runs as a small web server (webhook).
#
# Set these 4 values as environment variables on your host (do NOT hardcode secrets):
#   VERIFY_TOKEN     - any secret word you choose; you also type it into Meta's webhook page
#   WHATSAPP_TOKEN   - access token from Meta (WhatsApp > API Setup)
#   PHONE_NUMBER_ID  - the phone number ID shown on the same page
#   OWNER_NUMBER     - owner's WhatsApp number with country code, no +, e.g. 923001234567
#
# Start command on the host:  gunicorn whatsapp_agent:app

import os
import datetime
import requests
from flask import Flask, request

app = Flask(__name__)

VERIFY_TOKEN = os.environ.get("VERIFY_TOKEN", "change-me")
WHATSAPP_TOKEN = os.environ.get("WHATSAPP_TOKEN", "")
PHONE_NUMBER_ID = os.environ.get("PHONE_NUMBER_ID", "")
OWNER_NUMBER = os.environ.get("OWNER_NUMBER", "")

# ---- Change these for each restaurant ----
RESTAURANT = "Demo Restaurant"
MENU = {
    "1": ("Zinger Burger", 450),
    "2": ("Chicken Pizza (Medium)", 1100),
    "3": ("Club Sandwich", 400),
    "4": ("Fries", 200),
    "5": ("Cold Drink", 100),
}
# ------------------------------------------

ORDERS_FILE = "orders.txt"

# One session per customer, kept in memory (resets if the server restarts).
SESSIONS = {}

HELP = (
    "To order, send item numbers like:\n"
    "1x2, 4, 5x2  (means 2 of item 1, 1 of item 4, 2 of item 5)\n\n"
    "Other commands: menu, cart, clear, done"
)


def menu_text():
    lines = [f"*{RESTAURANT} Menu*"]
    for k, (name, price) in MENU.items():
        lines.append(f"{k}. {name} - Rs {price}")
    return "\n".join(lines)


def cart_text(cart):
    if not cart:
        return "Your cart is empty."
    total = 0
    lines = ["*Your order so far:*"]
    for k, qty in cart.items():
        name, price = MENU[k]
        total += price * qty
        lines.append(f"{qty} x {name} = Rs {price * qty}")
    lines.append(f"*Total: Rs {total}*")
    return "\n".join(lines)


def cart_total(cart):
    return sum(MENU[k][1] * q for k, q in cart.items())


def parse_items(text):
    """Turn '1x2, 4, 5x2' into {'1': 2, '4': 1, '5': 2}. Returns None if invalid."""
    result = {}
    for token in text.replace(",", " ").split():
        token = token.lower()
        if "x" in token:
            item, _, qty = token.partition("x")
        else:
            item, qty = token, "1"
        if item not in MENU or not qty.isdigit() or not (1 <= int(qty) <= 50):
            return None
        result[item] = result.get(item, 0) + int(qty)
    return result or None


def finish_order(sender, session):
    cart = session["cart"]
    total = cart_total(cart)
    lines = [
        "NEW ORDER",
        f"Time: {datetime.datetime.now():%Y-%m-%d %H:%M}",
        f"Customer: {session['name']}",
        f"WhatsApp: +{sender}",
        f"Address: {session['address']}",
    ]
    for k, qty in cart.items():
        lines.append(f"  {qty} x {MENU[k][0]}")
    lines.append(f"Total: Rs {total}")
    summary = "\n".join(lines)

    with open(ORDERS_FILE, "a", encoding="utf-8") as f:
        f.write(summary + "\n\n")
    if OWNER_NUMBER:
        send_whatsapp(OWNER_NUMBER, summary)
    return total


def handle_message(sender, text):
    """Core conversation logic. Returns the reply text. Easy to test without WhatsApp."""
    text = (text or "").strip()
    low = text.lower()
    s = SESSIONS.setdefault(sender, {"step": "ordering", "cart": {}})

    if s["step"] == "name":
        s["name"] = text[:60]
        s["step"] = "address"
        return "Thanks! Please send your full delivery address."

    if s["step"] == "address":
        s["address"] = text[:200]
        total = finish_order(sender, s)
        SESSIONS.pop(sender, None)
        return (
            f"Thank you {s['name']}! Your order is confirmed.\n"
            f"Total: Rs {total}\n"
            "The restaurant will contact you shortly."
        )

    if low in ("hi", "hello", "salam", "assalam o alaikum", "start", "menu"):
        return f"Assalam o Alaikum! Welcome to {RESTAURANT}.\n\n{menu_text()}\n\n{HELP}"
    if low == "cart":
        return cart_text(s["cart"])
    if low == "clear":
        s["cart"] = {}
        return "Cart cleared."
    if low == "done":
        if not s["cart"]:
            return "Your cart is empty. Send item numbers first.\n\n" + HELP
        s["step"] = "name"
        return cart_text(s["cart"]) + "\n\nWhat is your name?"

    items = parse_items(text)
    if items:
        for k, q in items.items():
            s["cart"][k] = s["cart"].get(k, 0) + q
        return cart_text(s["cart"]) + "\n\nSend more items, or type *done* to place the order."

    return "Sorry, I didn't understand that.\n\n" + HELP


def send_whatsapp(to, body):
    url = f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages"
    headers = {"Authorization": f"Bearer {WHATSAPP_TOKEN}"}
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "text",
        "text": {"body": body},
    }
    try:
        r = requests.post(url, headers=headers, json=payload, timeout=15)
        if r.status_code >= 300:
            print("WhatsApp send error:", r.status_code, r.text)
    except requests.RequestException as e:
        print("WhatsApp send failed:", e)


@app.route("/webhook", methods=["GET"])
def verify():
    # Meta calls this once when you save the webhook URL.
    if (
        request.args.get("hub.mode") == "subscribe"
        and request.args.get("hub.verify_token") == VERIFY_TOKEN
    ):
        return request.args.get("hub.challenge", ""), 200
    return "Forbidden", 403


@app.route("/webhook", methods=["POST"])
def incoming():
    data = request.get_json(silent=True) or {}
    try:
        for entry in data.get("entry", []):
            for change in entry.get("changes", []):
                for msg in change.get("value", {}).get("messages", []):
                    if msg.get("type") != "text":
                        send_whatsapp(msg["from"], "Please send text messages only.\n\n" + HELP)
                        continue
                    reply = handle_message(msg["from"], msg["text"]["body"])
                    send_whatsapp(msg["from"], reply)
    except Exception as e:  # never let an error make Meta retry forever
        print("Error handling webhook:", e)
    return "OK", 200


@app.route("/")
def home():
    return f"{RESTAURANT} order agent is running."


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
