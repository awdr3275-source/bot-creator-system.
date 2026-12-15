"""
Paqildoq Boti klon — do'kon boti + admin panel.
Stack: Python 3.11+, aiogram 3, MongoDB (motor).

ENV:
  BOT_TOKEN   — BotFather tokeni
  MONGO_URI   — MongoDB Atlas ulanish manzili
  ADMIN_IDS   — admin Telegram ID lari, vergul bilan: 123456,789012
  PORT        — Render o'zi beradi (health-check uchun)

Ishga tushirish: python bot.py
Admin panel: /admin
"""
import os, io, asyncio, logging, html, re, datetime as dt
from aiogram import Bot, Dispatcher, F, Router, BaseMiddleware
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart, Command, BaseFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (Message, CallbackQuery, ReplyKeyboardMarkup, KeyboardButton,
                           InlineKeyboardMarkup, InlineKeyboardButton, BufferedInputFile)
from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import ReturnDocument
from aiohttp import web

logging.basicConfig(level=logging.INFO)
TOKEN = os.environ["BOT_TOKEN"]
MONGO = os.environ["MONGO_URI"]
ADMINS = {int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()}
db = AsyncIOMotorClient(MONGO)["paqildoq"]

# ───────────────────────── Boshlang'ich ma'lumotlar ─────────────────────────
SEED = {
    "paq": ("PAQILDOQLAR 🧨", "💥", [
        ("Treniya", 100000), ("Mikki", 100000), ("Britanik", 100000), ("Titan", 100000),
        ("Mega", 200000), ("Atirgul", 250000), ("Chipah", 300000)]),
    "sal": ("SALYUT 🎆", "🎇", [
        ("7 shot", 250000), ("Volk 16", 300000), ("Panda 16", 300000), ("7D 19talik", 400000),
        ("9D 19talik", 450000), ("Cake 25", 720000), ("Munston 36", 825000),
        ("Lixoradka 36", 850000), ("Korolevskiy 36", 800000), ("Batareya 49", 900000),
        ("Korolevskiy 64", 1600000), ("Korolevskiy 100", 1400000), ("Karnaval noch 100", 1600000)]),
}
DEFAULTS = dict(
    card="0000 0000 0000 0000", card_type="UzCard", card_owner="A.A",
    phone="+998000000000", operator="username", delivery_price=50000, cashback=3,
    about=("Sahifamizga xush kelibsiz!\n\nBizning maqsadimiz — bayramlar, tadbirlar va "
           "pirotexnikaga yetkazib berish ❗️\n\n🛡 Xavfsizlik — doimo birinchi o'rinda!\n\n"
           "Barcha faoliyat amaldagi qonunchilik va xavfsizlik talablariga muvofiq olib boriladi."),
    photo=None,
)
STATUS = {"new": "🆕 Yangi (chek tekshirilmoqda)", "accepted": "✅ Tasdiqlandi",
          "done": "📦 Yakunlandi", "rejected": "❌ Rad etildi"}
CANCEL = "❌ Bekor qilish"
A_CANCEL = "❌ Bekor"


# ───────────────────────── Yordamchilar ─────────────────────────
def esc(s): return html.escape(str(s))
def money(n): return f"{int(n):,}".replace(",", " ")
def now(): return dt.datetime.utcnow()


def kb(rows):
    return ReplyKeyboardMarkup(resize_keyboard=True, keyboard=[
        [b if isinstance(b, KeyboardButton) else KeyboardButton(text=b) for b in r] for r in rows])


def ikb(rows):
    out = []
    for r in rows:
        line = []
        for t, d in r:
            if d.startswith(("http", "tg://")):
                line.append(InlineKeyboardButton(text=t, url=d))
            else:
                line.append(InlineKeyboardButton(text=t, callback_data=d))
        out.append(line)
    return InlineKeyboardMarkup(inline_keyboard=out)


async def get_settings():
    doc = await db.settings.find_one({"_id": 1}) or {}
    return {**DEFAULTS, **doc}


async def next_id(name):
    d = await db.counters.find_one_and_update({"_id": name}, {"$inc": {"n": 1}},
                                              upsert=True, return_document=ReturnDocument.AFTER)
    return d["n"]


async def seed():
    if await db.cats.count_documents({}):
        return
    n = 0
    for i, (key, (title, emoji, items)) in enumerate(SEED.items()):
        await db.cats.insert_one({"_id": key, "title": title, "emoji": emoji, "order": i})
        for name, price in items:
            n += 1
            await db.products.insert_one({"_id": f"p{n}", "cat": key, "name": name,
                                          "price": price, "active": True})
    await db.counters.update_one({"_id": "prod"}, {"$set": {"n": n}}, upsert=True)


async def safe_edit(msg, text, markup=None):
    try:
        if msg.photo or msg.document:
            await msg.edit_caption(caption=text, reply_markup=markup)
        else:
            await msg.edit_text(text, reply_markup=markup)
    except Exception:
        pass


async def main_kb(uid):
    u = await db.users.find_one({"_id": uid}) or {}
    n = sum((u.get("cart") or {}).values())
    return kb([["🛍 Mahsulotlar", "🔎 Qidiruv"], [f"🛒 Savat ({n})", "📋 Buyurtmalarim"],
               ["❤️ Sevimlilar", "🎁 Bonuslarim"], ["📞 Aloqa", "ℹ️ Biz haqimizda"]])


def order_text(o, admin=False):
    lines = [f"{i}. {esc(x['name'])} — {x['qty']} × {money(x['price'])} = "
             f"{money(x['qty'] * x['price'])} so'm" for i, x in enumerate(o["items"], 1)]
    t = f"🧾 <b>Buyurtma №{o['_id']}</b> — {STATUS[o['status']]}\n\n" + "\n".join(lines)
    if o["delivery"]:
        t += f"\n🚚 Yetkazib berish: {money(o['delivery'])} so'm"
    kind = "🚚 Yetkazib berish" if o["kind"] == "delivery" else "🏃 Olib ketish"
    t += (f"\n\n💰 Jami: {money(o['total'])} so'm\n🏷 Turi: {kind}\n"
          f"👤 Ism: {esc(o['name'])}\n📞 Telefon: {esc(o['phone'])}")
    if o.get("address"):
        t += f"\n📍 Manzil: {esc(o['address'])}"
    if admin:
        t += f"\n🆔 User: <code>{o['uid']}</code>"
    return t


def order_kb(o):
    rows = []
    if o["status"] == "new":
        rows.append([("✅ Qabul qilish", f"ord:{o['_id']}:ok"), ("❌ Rad etish", f"ord:{o['_id']}:no")])
    elif o["status"] == "accepted":
        rows.append([("📦 Yakunlash (+keshbek)", f"ord:{o['_id']}:done"), ("❌ Rad etish", f"ord:{o['_id']}:no")])
    rows.append([("🧾 Chek", f"rcp:{o['_id']}"), ("💬 Mijoz", f"tg://user?id={o['uid']}")])
    return ikb(rows)


# ───────────────────────── Middleware: ro'yxat + ban ─────────────────────────
class Mw(BaseMiddleware):
    async def __call__(self, handler, event, data):
        u = event.from_user
        doc = await db.users.find_one_and_update(
            {"_id": u.id},
            {"$set": {"name": u.full_name, "username": u.username},
             "$setOnInsert": {"joined": now(), "cart": {}, "favs": [], "bonus": 0,
                              "account": 0, "banned": False, "sel": None}},
            upsert=True, return_document=ReturnDocument.AFTER)
        if doc.get("banned") and u.id not in ADMINS:
            return
        return await handler(event, data)


class IsAdmin(BaseFilter):
    async def __call__(self, ev):
        return ev.from_user.id in ADMINS


# ───────────────────────── Holatlar ─────────────────────────
class Order(StatesGroup):
    name = State(); phone = State(); kind = State(); region = State()
    address = State(); confirm = State(); receipt = State()
class Topup(StatesGroup):
    amount = State(); receipt = State()
class Search(StatesGroup):
    q = State()
class Adm(StatesGroup):
    edit = State(); p_name = State(); p_price = State(); c_title = State(); c_emoji = State()
    ban = State(); bc = State(); bonus_id = State(); bonus_amt = State(); setv = State()


user = Router()
admin = Router()
admin.message.filter(IsAdmin())
admin.callback_query.filter(IsAdmin())


# ═════════════════════════ FOYDALANUVCHI QISMI ═════════════════════════
async def greet(m: Message):
    s = await get_settings()
    if s.get("photo"):
        await m.answer_photo(s["photo"])
    await m.answer(f"👋 Assalomu alaykum, {esc(m.from_user.first_name)}!\n\n"
                   "🛒 Do'konimizga xush kelibsiz.\n\n"
                   "Mahsulotlarni ko'rish uchun «🛍 Mahsulotlar» tugmasini bosing.",
                   reply_markup=await main_kb(m.from_user.id))


@user.message(CommandStart())
async def start(m: Message, state: FSMContext):
    await state.clear()
    await greet(m)


@user.message(F.text == CANCEL)
async def cancel(m: Message, state: FSMContext):
    await state.clear()
    await greet(m)


# ---- Menyu tugmalari (har qanday holatda ishlaydi) ----
@user.message(F.text == "🛍 Mahsulotlar")
async def cats(m: Message, state: FSMContext):
    await state.clear()
    cs = await db.cats.find().sort("order").to_list(50)
    await m.answer("🛍 Bo'limlardan birini tanlang:", reply_markup=ikb([[(c["title"], f"cat:{c['_id']}")] for c in cs]))


@user.callback_query(F.data == "cats")
async def cats_cb(c: CallbackQuery):
    cs = await db.cats.find().sort("order").to_list(50)
    await c.message.edit_text("🛍 Bo'limlardan birini tanlang:", reply_markup=ikb([[(x["title"], f"cat:{x['_id']}")] for x in cs]))


@user.callback_query(F.data.startswith("cat:"))
async def cat(c: CallbackQuery):
    key = c.data.split(":")[1]
    ct = await db.cats.find_one({"_id": key})
    if not ct:
        return await c.answer("Bo'lim topilmadi")
    ps = await db.products.find({"cat": key, "active": True}).to_list(300)
    rows = [[(f"{ct['emoji']} {p['name']} – {money(p['price'])} so'm", f"prod:{p['_id']}")] for p in ps]
    rows.append([("⏪ Orqaga", "cats")])
    await c.message.edit_text(f"📁 {esc(ct['title'])}\n\n👇 Mahsulotni tanlang:", reply_markup=ikb(rows))
    await c.answer()


async def product_card(c: CallbackQuery, pid):
    p = await db.products.find_one({"_id": pid})
    if not p or not p["active"]:
        return await c.answer("Mahsulot mavjud emas", show_alert=True)
    ct = await db.cats.find_one({"_id": p["cat"]}) or {"emoji": "💥"}
    u = await db.users.find_one({"_id": c.from_user.id})
    fav = pid in u.get("favs", [])
    q = u.get("cart", {}).get(pid, 0)
    t = (f"{ct['emoji']} <b>{esc(p['name'])}</b>\n💰 Narxi: {money(p['price'])} so'm"
         + (f"\n🛒 Savatda: {q} ta" if q else ""))
    await c.message.edit_text(t, reply_markup=ikb([
        [("➕ Savatga qo'shish", f"add:{pid}")],
        [("💔 Sevimlidan olish" if fav else "❤️ Sevimlilarga", f"fav:{pid}")],
        [("⏪ Orqaga", f"cat:{p['cat']}")]]))


@user.callback_query(F.data.startswith("prod:"))
async def prod(c: CallbackQuery):
    await product_card(c, c.data.split(":")[1]); await c.answer()


@user.callback_query(F.data.startswith("add:"))
async def add(c: CallbackQuery):
    pid = c.data.split(":")[1]
    await db.users.update_one({"_id": c.from_user.id}, {"$inc": {f"cart.{pid}": 1}, "$set": {"sel": pid}})
    await c.answer("✅ Savatga qo'shildi")
    await product_card(c, pid)


@user.callback_query(F.data.startswith("fav:"))
async def fav(c: CallbackQuery):
    pid = c.data.split(":")[1]
    u = await db.users.find_one({"_id": c.from_user.id})
    op = "$pull" if pid in u.get("favs", []) else "$addToSet"
    await db.users.update_one({"_id": c.from_user.id}, {op: {"favs": pid}})
    await product_card(c, pid)
    await c.answer("Yangilandi")


# ---- Savat ----
async def cart_view(uid):
    u = await db.users.find_one({"_id": uid})
    items = []
    for pid, q in (u.get("cart") or {}).items():
        p = await db.products.find_one({"_id": pid})
        if p and p["active"] and q > 0:
            items.append((p, q))
    if not items:
        return None, None, 0, []
    cs = {x["_id"]: x for x in await db.cats.find().to_list(50)}
    lines, rows, total = [], [], 0
    for i, (p, q) in enumerate(items, 1):
        e = cs.get(p["cat"], {}).get("emoji", "💥")
        s = p["price"] * q
        total += s
        lines.append(f"{i}. {e} {esc(p['name'])}\n    {q} × {money(p['price'])} = {money(s)} so'm")
        rows.append([("➖", f"dec:{p['_id']}"), (f"{e} {p['name']} ({q})", "noop"), ("➕", f"inc:{p['_id']}")])
    rows += [[("🗑 O'chirish", "delsel")], [("✅ Buyurtma berish", "checkout")], [("🗑 Savatni tozalash", "clear")]]
    text = "🛒 Savatingiz:\n\n" + "\n\n".join(lines) + f"\n\n💰 Jami: {money(total)} so'm"
    return text, ikb(rows), total, items


@user.message(F.text.startswith("🛒 Savat"))
async def cart(m: Message, state: FSMContext):
    await state.clear()
    text, markup, _, _ = await cart_view(m.from_user.id)
    if not text:
        return await m.answer("🛒 Savatingiz bo'sh.", reply_markup=await main_kb(m.from_user.id))
    await m.answer(text, reply_markup=markup)


async def refresh_cart(c: CallbackQuery):
    text, markup, _, _ = await cart_view(c.from_user.id)
    try:
        if text:
            await c.message.edit_text(text, reply_markup=markup)
        else:
            await c.message.edit_text("🛒 Savatingiz bo'sh.")
    except Exception:
        pass
    await c.message.answer("🛒", reply_markup=await main_kb(c.from_user.id)) if False else None


@user.callback_query(F.data == "noop")
async def noop(c: CallbackQuery): await c.answer()


@user.callback_query(F.data.startswith(("inc:", "dec:")))
async def incdec(c: CallbackQuery):
    act, pid = c.data.split(":")
    u = await db.users.find_one({"_id": c.from_user.id})
    q = u.get("cart", {}).get(pid, 0) + (1 if act == "inc" else -1)
    if q <= 0:
        await db.users.update_one({"_id": c.from_user.id}, {"$unset": {f"cart.{pid}": ""}})
    else:
        await db.users.update_one({"_id": c.from_user.id}, {"$set": {f"cart.{pid}": q, "sel": pid}})
    await refresh_cart(c); await c.answer()


@user.callback_query(F.data == "delsel")
async def delsel(c: CallbackQuery):
    u = await db.users.find_one({"_id": c.from_user.id})
    cart_ = u.get("cart", {})
    pid = u.get("sel") if u.get("sel") in cart_ else (list(cart_)[-1] if cart_ else None)
    if pid:
        await db.users.update_one({"_id": c.from_user.id}, {"$unset": {f"cart.{pid}": ""}})
    await refresh_cart(c); await c.answer("O'chirildi")


@user.callback_query(F.data == "clear")
async def clear(c: CallbackQuery):
    await db.users.update_one({"_id": c.from_user.id}, {"$set": {"cart": {}}})
    await refresh_cart(c); await c.answer("Savat tozalandi")


# ---- Buyurtma berish ----
@user.callback_query(F.data == "checkout")
async def checkout(c: CallbackQuery, state: FSMContext):
    _, _, total, _ = await cart_view(c.from_user.id)
    if not total:
        return await c.answer("Savat bo'sh", show_alert=True)
    await state.set_state(Order.name)
    await c.message.answer("👤 Ismingizni yozing:", reply_markup=kb([[c.from_user.first_name], [CANCEL]]))
    await c.answer()


@user.message(Order.name, F.text)
async def o_name(m: Message, state: FSMContext):
    await state.update_data(name=m.text.strip()[:60])
    await state.set_state(Order.phone)
    await m.answer("📞 Telefon raqamingizni yuboring:", reply_markup=kb([
        [KeyboardButton(text="📞 Raqamni yuborish", request_contact=True)], [CANCEL]]))


@user.message(Order.phone)
async def o_phone(m: Message, state: FSMContext):
    raw = m.contact.phone_number if m.contact else (m.text or "")
    d = re.sub(r"\D", "", raw)
    if len(d) == 9: d = "998" + d
    if len(d) != 12:
        return await m.answer("❗️ Raqam noto'g'ri. Masalan: +998901234567")
    await state.update_data(phone="+" + d)
    await state.set_state(Order.kind)
    await m.answer("🚚 Buyurtmani qanday olasiz?", reply_markup=kb([["🚚 Yetkazib berish", "🏃 Olib ketaman"], [CANCEL]]))


async def show_confirm(m: Message, state: FSMContext):
    d = await state.get_data()
    _, _, total, items = await cart_view(m.chat.id)
    s = await get_settings()
    fee = s["delivery_price"] if d["kind"] == "delivery" else 0
    lines = [f"{i}. {esc(p['name'])} — {q} × {money(p['price'])} = {money(q * p['price'])} so'm"
             for i, (p, q) in enumerate(items, 1)]
    t = "✅ Buyurtmangizni tasdiqlang:\n\n" + "\n".join(lines)
    if fee: t += f"\n🚚 Yetkazib berish: {money(fee)} so'm"
    t += (f"\n\n💰 Jami: {money(total + fee)} so'm\n\n🏷 Turi: "
          f"{'🚚 Yetkazib berish' if fee else '🏃 Olib ketish'}\n👤 Ism: {esc(d['name'])}\n"
          f"📞 Telefon: {d['phone']}")
    if d.get("address"): t += f"\n📍 Manzil: {esc(d['address'])}"
    t += "\n💳 To'lov: Karta (chek bilan)"
    await state.update_data(fee=fee)
    await state.set_state(Order.confirm)
    await m.answer(t, reply_markup=kb([["✅ Tasdiqlash"], [CANCEL]]))


@user.message(Order.kind, F.text.in_({"🚚 Yetkazib berish", "🏃 Olib ketaman"}))
async def o_kind(m: Message, state: FSMContext):
    if m.text.startswith("🚚"):
        s = await get_settings()
        await state.update_data(kind="delivery")
        await state.set_state(Order.region)
        await m.answer("📍 Yetkazib berish hududini tanlang:", reply_markup=kb([[CANCEL]]))
        await m.answer("👇", reply_markup=ikb([[(f"O'ZBEKISTON BO'YLAB – {money(s['delivery_price'])} so'm", "region")]]))
    else:
        await state.update_data(kind="pickup", address=None)
        await show_confirm(m, state)


@user.callback_query(Order.region, F.data == "region")
async def o_region(c: CallbackQuery, state: FSMContext):
    await state.set_state(Order.address)
    await c.message.answer("📍 Manzilingizni yozing (viloyat, tuman, ko'cha, uy):")
    await c.answer()


@user.message(Order.address, F.text)
async def o_addr(m: Message, state: FSMContext):
    await state.update_data(address=m.text.strip()[:250])
    await show_confirm(m, state)


@user.message(Order.confirm, F.text == "✅ Tasdiqlash")
async def o_confirm(m: Message, state: FSMContext):
    d = await state.get_data()
    _, _, total, _ = await cart_view(m.from_user.id)
    if not total:
        await state.clear()
        return await m.answer("Savat bo'sh.", reply_markup=await main_kb(m.from_user.id))
    s = await get_settings()
    grand = total + d.get("fee", 0)
    await state.update_data(grand=grand)
    await state.set_state(Order.receipt)
    await m.answer(f"💳 To'lov uchun karta:\n\n💳 {esc(s['card_type'])}\n<code>{esc(s['card'])}</code>\n"
                   f"👤 {esc(s['card_owner'])}\n💰 To'lov summasi: {money(grand)} so'm\n\n"
                   "✅ To'lovni amalga oshirgach, chek (skrinshot yoki rasm) yuboring.",
                   reply_markup=kb([[CANCEL]]))


@user.message(Order.receipt, F.photo | F.document)
async def o_receipt(m: Message, state: FSMContext):
    d = await state.get_data()
    _, _, total, items = await cart_view(m.from_user.id)
    if not items:
        await state.clear()
        return await m.answer("Savat bo'sh.", reply_markup=await main_kb(m.from_user.id))
    fid = m.photo[-1].file_id if m.photo else m.document.file_id
    oid = await next_id("order")
    o = {"_id": oid, "uid": m.from_user.id, "name": d["name"], "phone": d["phone"], "kind": d["kind"],
         "address": d.get("address"), "delivery": d.get("fee", 0), "total": total + d.get("fee", 0),
         "items": [{"pid": p["_id"], "name": p["name"], "price": p["price"], "qty": q} for p, q in items],
         "status": "new", "receipt": fid, "is_photo": bool(m.photo), "created": now()}
    await db.orders.insert_one(o)
    await db.users.update_one({"_id": m.from_user.id}, {"$set": {"cart": {}}})
    await state.clear()
    await m.answer(f"✅ Buyurtmangiz qabul qilindi! № {oid}\nOperator chekni tekshirgach, siz bilan bog'lanadi.",
                   reply_markup=await main_kb(m.from_user.id))
    for a in ADMINS:
        try:
            send = m.bot.send_photo if o["is_photo"] else m.bot.send_document
            await send(a, fid, caption="🔔 Yangi buyurtma!\n\n" + order_text(o, True), reply_markup=order_kb(o))
        except Exception:
            logging.exception("admin notify")


# ---- Buyurtmalarim / Sevimlilar / Qidiruv / Bonus / Aloqa / Haqida ----
@user.message(F.text == "📋 Buyurtmalarim")
async def my_orders(m: Message, state: FSMContext):
    await state.clear()
    os_ = await db.orders.find({"uid": m.from_user.id}).sort("_id", -1).to_list(10)
    if not os_:
        return await m.answer("📋 Sizda hali buyurtmalar yo'q.")
    await m.answer("📋 <b>So'nggi buyurtmalaringiz:</b>\n\n" + "\n\n".join(
        f"№{o['_id']} — {money(o['total'])} so'm\n{STATUS[o['status']]}" for o in os_))


@user.message(F.text == "❤️ Sevimlilar")
async def favs(m: Message, state: FSMContext):
    await state.clear()
    u = await db.users.find_one({"_id": m.from_user.id})
    ps = [p async for p in db.products.find({"_id": {"$in": u.get("favs", [])}, "active": True})]
    if not ps:
        return await m.answer("❤️ Sevimlilar ro'yxati bo'sh.")
    await m.answer("❤️ Sevimlilar:", reply_markup=ikb([[(f"{p['name']} – {money(p['price'])} so'm", f"prod:{p['_id']}")] for p in ps]))


@user.message(F.text == "🔎 Qidiruv")
async def search_start(m: Message, state: FSMContext):
    await state.set_state(Search.q)
    await m.answer("🔎 Mahsulot nomini yozing:", reply_markup=kb([[CANCEL]]))


@user.message(Search.q, F.text)
async def search_do(m: Message, state: FSMContext):
    ps = await db.products.find({"active": True, "name": {"$regex": re.escape(m.text.strip()), "$options": "i"}}).to_list(30)
    await state.clear()
    if not ps:
        return await m.answer("😕 Hech narsa topilmadi.", reply_markup=await main_kb(m.from_user.id))
    await m.answer("🔎 Natijalar:", reply_markup=await main_kb(m.from_user.id))
    await m.answer("👇", reply_markup=ikb([[(f"{p['name']} – {money(p['price'])} so'm", f"prod:{p['_id']}")] for p in ps]))


@user.message(F.text == "🎁 Bonuslarim")
async def bonus(m: Message, state: FSMContext):
    await state.clear()
    u = await db.users.find_one({"_id": m.from_user.id})
    s = await get_settings()
    await m.answer(f"🎁 <b>Bonuslarim</b>\n\n💰 Balans: {money(u.get('bonus', 0))} so'm\n"
                   f"💼 Hisob: {money(u.get('account', 0))} so'm\n\n"
                   f"♻️ Har yakunlangan buyurtmadan {s['cashback']}% keshbek olasiz.\n"
                   "🛒 Buyurtma summasining 50% gacha qismini bonus bilan to'lash mumkin.\n"
                   "💼 Hisobni to'ldirib, buyurtmani to'liq hisobdan to'lash mumkin.",
                   reply_markup=ikb([[("💰 Hisobni to'ldirish", "topup")]]))


@user.callback_query(F.data == "topup")
async def topup(c: CallbackQuery, state: FSMContext):
    await state.set_state(Topup.amount)
    await c.message.answer("💰 To'ldirish summasini kiriting (so'm):", reply_markup=kb([[CANCEL]]))
    await c.answer()


@user.message(Topup.amount, F.text)
async def topup_amt(m: Message, state: FSMContext):
    d = re.sub(r"\D", "", m.text)
    if not d or int(d) < 1000:
        return await m.answer("❗️ Summani raqamda kiriting.")
    s = await get_settings()
    await state.update_data(amount=int(d))
    await state.set_state(Topup.receipt)
    await m.answer(f"💳 {esc(s['card_type'])}\n<code>{esc(s['card'])}</code>\n👤 {esc(s['card_owner'])}\n"
                   f"💰 Summa: {money(int(d))} so'm\n\n✅ To'lovdan so'ng chek yuboring.")


@user.message(Topup.receipt, F.photo | F.document)
async def topup_rcp(m: Message, state: FSMContext):
    d = await state.get_data()
    fid = m.photo[-1].file_id if m.photo else m.document.file_id
    tid = await next_id("topup")
    await db.topups.insert_one({"_id": tid, "uid": m.from_user.id, "amount": d["amount"], "status": "new", "created": now()})
    await state.clear()
    await m.answer("✅ So'rov yuborildi. Admin tasdiqlagach hisobingiz to'ldiriladi.", reply_markup=await main_kb(m.from_user.id))
    for a in ADMINS:
        try:
            send = m.bot.send_photo if m.photo else m.bot.send_document
            await send(a, fid, caption=f"💰 Hisob to'ldirish №{tid}\n👤 {esc(m.from_user.full_name)} (<code>{m.from_user.id}</code>)\n"
                       f"Summa: {money(d['amount'])} so'm",
                       reply_markup=ikb([[("✅ Tasdiqlash", f"top:{tid}:ok"), ("❌ Rad", f"top:{tid}:no")]]))
        except Exception:
            pass


@user.message(F.text == "📞 Aloqa")
async def contact(m: Message, state: FSMContext):
    await state.clear()
    s = await get_settings()
    await m.answer(f"📞 <b>Biz bilan bog'lanish</b>\n\n☎️ Telefon: {esc(s['phone'])}",
                   reply_markup=ikb([[("✍️ Operatorga yozish", f"https://t.me/{s['operator'].lstrip('@')}")]]))


@user.message(F.text == "ℹ️ Biz haqimizda")
async def about(m: Message, state: FSMContext):
    await state.clear()
    s = await get_settings()
    await m.answer(f"ℹ️ <b>Biz haqimizda</b>\n\n{esc(s['about'])}")


# ═════════════════════════ ADMIN QISMI ═════════════════════════
def admin_kb():
    return kb([["📊 Statistika", "📦 Barcha buyurtmalar"], ["🛠 Mahsulotlar boshqaruvi", "👥 Foydalanuvchilar"],
               ["📢 Xabar yuborish", "🎁 Bonus berish"], ["⚙️ Sozlamalar", "🔙 Chiqish"]])


@admin.message(Command("admin"))
async def adm_open(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("👑 <b>Admin panel</b>", reply_markup=admin_kb())


@admin.message(F.text == "🔙 Chiqish")
async def adm_exit(m: Message, state: FSMContext):
    await state.clear()
    await greet(m)


@admin.message(F.text == A_CANCEL)
async def adm_cancel(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Bekor qilindi.", reply_markup=admin_kb())


# ---- Statistika ----
@admin.message(F.text == "📊 Statistika")
async def stats(m: Message, state: FSMContext):
    await state.clear()
    today = now().replace(hour=0, minute=0, second=0, microsecond=0)
    users = await db.users.count_documents({})
    new_u = await db.users.count_documents({"joined": {"$gte": today}})
    banned = await db.users.count_documents({"banned": True})
    cnt = {k: await db.orders.count_documents({"status": k}) for k in STATUS}
    today_o = await db.orders.count_documents({"created": {"$gte": today}})
    good = {"$match": {"status": {"$in": ["accepted", "done"]}}}
    rev = await db.orders.aggregate([good, {"$group": {"_id": None, "s": {"$sum": "$total"}}}]).to_list(1)
    rev_today = await db.orders.aggregate([{"$match": {"status": {"$in": ["accepted", "done"]}, "created": {"$gte": today}}},
                                           {"$group": {"_id": None, "s": {"$sum": "$total"}}}]).to_list(1)
    top = await db.orders.aggregate([good, {"$unwind": "$items"}, {"$group": {"_id": "$items.name", "q": {"$sum": "$items.qty"}}},
                                     {"$sort": {"q": -1}}, {"$limit": 5}]).to_list(5)
    prods = await db.products.count_documents({})
    t = (f"📊 <b>Statistika</b>\n\n👥 Foydalanuvchilar: {users} (bugun +{new_u}, ban: {banned})\n"
         f"🛍 Mahsulotlar: {prods}\n\n📦 Buyurtmalar (bugun {today_o}):\n"
         + "\n".join(f"  {STATUS[k]}: {v}" for k, v in cnt.items())
         + f"\n\n💰 Tushum: {money(rev[0]['s'] if rev else 0)} so'm (bugun {money(rev_today[0]['s'] if rev_today else 0)})")
    if top:
        t += "\n\n🏆 Top mahsulotlar:\n" + "\n".join(f"  {i}. {esc(x['_id'])} — {x['q']} ta" for i, x in enumerate(top, 1))
    await m.answer(t)


# ---- Buyurtmalar ----
@admin.message(F.text == "📦 Barcha buyurtmalar")
async def adm_orders(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("📦 Qaysi buyurtmalar?", reply_markup=ikb(
        [[(STATUS[k], f"ol:{k}")] for k in STATUS] + [[("📚 Hammasi", "ol:all")]]))


@admin.callback_query(F.data.startswith("ol:"))
async def adm_ol(c: CallbackQuery):
    k = c.data.split(":")[1]
    os_ = await db.orders.find({} if k == "all" else {"status": k}).sort("_id", -1).to_list(15)
    if not os_:
        return await c.answer("Bo'sh", show_alert=True)
    await c.message.edit_text("📦 So'nggi 15 ta:", reply_markup=ikb(
        [[(f"№{o['_id']} · {money(o['total'])} · {o['name']} · {STATUS[o['status']][:2]}", f"ov:{o['_id']}")] for o in os_]
        + [[("⏪ Orqaga", "olback")]]))
    await c.answer()


@admin.callback_query(F.data == "olback")
async def adm_olback(c: CallbackQuery):
    await c.message.edit_text("📦 Qaysi buyurtmalar?", reply_markup=ikb(
        [[(STATUS[k], f"ol:{k}")] for k in STATUS] + [[("📚 Hammasi", "ol:all")]]))


@admin.callback_query(F.data.startswith("ov:"))
async def adm_ov(c: CallbackQuery):
    o = await db.orders.find_one({"_id": int(c.data.split(":")[1])})
    if o:
        await c.message.answer(order_text(o, True), reply_markup=order_kb(o))
    await c.answer()


@admin.callback_query(F.data.startswith("rcp:"))
async def adm_rcp(c: CallbackQuery):
    o = await db.orders.find_one({"_id": int(c.data.split(":")[1])})
    if o:
        send = c.bot.send_photo if o.get("is_photo") else c.bot.send_document
        await send(c.from_user.id, o["receipt"], caption=f"🧾 №{o['_id']} cheki")
    await c.answer()


@admin.callback_query(F.data.startswith("ord:"))
async def ord_act(c: CallbackQuery):
    _, oid, act = c.data.split(":")
    allowed = {"ok": ["new"], "done": ["accepted", "new"], "no": ["new", "accepted"]}[act]
    new = {"ok": "accepted", "done": "done", "no": "rejected"}[act]
    o = await db.orders.find_one_and_update({"_id": int(oid), "status": {"$in": allowed}},
                                            {"$set": {"status": new}}, return_document=ReturnDocument.AFTER)
    if not o:
        return await c.answer("Holat allaqachon o'zgargan", show_alert=True)
    msg = {"ok": f"✅ Buyurtmangiz №{oid} tasdiqlandi. Tez orada siz bilan bog'lanamiz.",
           "no": f"❌ Buyurtmangiz №{oid} rad etildi. Savollar uchun «📞 Aloqa» bo'limiga yozing.",
           "done": f"📦 Buyurtmangiz №{oid} yakunlandi. Xaridingiz uchun rahmat!"}[act]
    if act == "done":
        s = await get_settings()
        cb = (o["total"] - o["delivery"]) * s["cashback"] // 100
        if cb:
            await db.users.update_one({"_id": o["uid"]}, {"$inc": {"bonus": cb}})
            msg += f"\n♻️ Keshbek: +{money(cb)} so'm bonus balansingizga qo'shildi."
    try:
        await c.bot.send_message(o["uid"], msg)
    except Exception:
        pass
    await safe_edit(c.message, order_text(o, True), order_kb(o))
    await c.answer("Bajarildi")


@admin.callback_query(F.data.startswith("top:"))
async def top_act(c: CallbackQuery):
    _, tid, act = c.data.split(":")
    t = await db.topups.find_one_and_update({"_id": int(tid), "status": "new"},
                                            {"$set": {"status": "ok" if act == "ok" else "no"}},
                                            return_document=ReturnDocument.AFTER)
    if not t:
        return await c.answer("Allaqachon ko'rib chiqilgan", show_alert=True)
    if act == "ok":
        await db.users.update_one({"_id": t["uid"]}, {"$inc": {"account": t["amount"]}})
        txt = f"✅ Hisobingiz {money(t['amount'])} so'mga to'ldirildi."
    else:
        txt = "❌ Hisob to'ldirish so'rovi rad etildi."
    try:
        await c.bot.send_message(t["uid"], txt)
    except Exception:
        pass
    await safe_edit(c.message, (c.message.caption or "") + f"\n\n{'✅ Tasdiqlandi' if act == 'ok' else '❌ Rad etildi'}")
    await c.answer()


# ---- Mahsulotlar boshqaruvi ----
async def adm_cats_view():
    cs = await db.cats.find().sort("order").to_list(50)
    rows = [[(c["title"], f"ac:{c['_id']}")] for c in cs] + [[("➕ Bo'lim qo'shish", "addcat")]]
    return "🛠 <b>Bo'limlar:</b>", ikb(rows)


@admin.message(F.text == "🛠 Mahsulotlar boshqaruvi")
async def adm_prod(m: Message, state: FSMContext):
    await state.clear()
    t, k = await adm_cats_view()
    await m.answer(t, reply_markup=k)


@admin.callback_query(F.data == "acats")
async def acats(c: CallbackQuery):
    t, k = await adm_cats_view()
    await c.message.edit_text(t, reply_markup=k); await c.answer()


@admin.callback_query(F.data.startswith("ac:"))
async def ac(c: CallbackQuery):
    key = c.data.split(":")[1]
    ct = await db.cats.find_one({"_id": key})
    ps = await db.products.find({"cat": key}).to_list(300)
    rows = [[(f"{'✅' if p['active'] else '🚫'} {p['name']} – {money(p['price'])}", f"ap:{p['_id']}")] for p in ps]
    rows += [[("➕ Mahsulot qo'shish", f"addp:{key}")], [("🗑 Bo'limni o'chirish", f"dc:{key}")], [("⏪ Orqaga", "acats")]]
    await c.message.edit_text(f"📁 {esc(ct['title'])} — {len(ps)} ta mahsulot", reply_markup=ikb(rows)); await c.answer()


@admin.callback_query(F.data.startswith("dc:"))
async def dc(c: CallbackQuery):
    key = c.data.split(":")[1]
    if c.data.endswith(":yes"):
        pass
    await c.message.edit_text("⚠️ Bo'lim va undagi barcha mahsulotlar o'chiriladi. Ishonchingiz komilmi?",
                              reply_markup=ikb([[("✅ Ha, o'chirish", f"dcy:{key}"), ("⏪ Yo'q", f"ac:{key}")]]))
    await c.answer()


@admin.callback_query(F.data.startswith("dcy:"))
async def dcy(c: CallbackQuery):
    key = c.data.split(":")[1]
    await db.products.delete_many({"cat": key})
    await db.cats.delete_one({"_id": key})
    t, k = await adm_cats_view()
    await c.message.edit_text(t, reply_markup=k); await c.answer("O'chirildi")


async def p_card(c: CallbackQuery, pid):
    p = await db.products.find_one({"_id": pid})
    if not p:
        return await c.answer("Topilmadi")
    await c.message.edit_text(
        f"🛍 <b>{esc(p['name'])}</b>\n💰 {money(p['price'])} so'm\n👁 {'Ko`rinadi' if p['active'] else 'Yashirin'}",
        reply_markup=ikb([[("✏️ Nomi", f"ep:{pid}:name"), ("💰 Narxi", f"ep:{pid}:price")],
                          [("🚫 Yashirish" if p["active"] else "✅ Ko'rsatish", f"tp:{pid}")],
                          [("🗑 O'chirish", f"dp:{pid}")], [("⏪ Orqaga", f"ac:{p['cat']}")]]))


@admin.callback_query(F.data.startswith("ap:"))
async def ap(c: CallbackQuery):
    await p_card(c, c.data.split(":")[1]); await c.answer()


@admin.callback_query(F.data.startswith("tp:"))
async def tp(c: CallbackQuery):
    pid = c.data.split(":")[1]
    p = await db.products.find_one({"_id": pid})
    await db.products.update_one({"_id": pid}, {"$set": {"active": not p["active"]}})
    await p_card(c, pid); await c.answer()


@admin.callback_query(F.data.startswith("dp:"))
async def dp(c: CallbackQuery):
    pid = c.data.split(":")[1]
    p = await db.products.find_one({"_id": pid})
    await db.products.delete_one({"_id": pid})
    await c.answer("O'chirildi")
    c.data = f"ac:{p['cat']}"
    await ac(c)


@admin.callback_query(F.data.startswith("ep:"))
async def ep(c: CallbackQuery, state: FSMContext):
    _, pid, field = c.data.split(":")
    await state.set_state(Adm.edit)
    await state.update_data(pid=pid, field=field)
    await c.message.answer("Yangi nomni yozing:" if field == "name" else "Yangi narxni yozing (so'm):", reply_markup=kb([[A_CANCEL]]))
    await c.answer()


@admin.message(Adm.edit, F.text)
async def ep_save(m: Message, state: FSMContext):
    d = await state.get_data()
    if d["field"] == "price":
        v = re.sub(r"\D", "", m.text)
        if not v: return await m.answer("Faqat raqam yozing.")
        v = int(v)
    else:
        v = m.text.strip()[:60]
    await db.products.update_one({"_id": d["pid"]}, {"$set": {d["field"]: v}})
    await state.clear()
    await m.answer("✅ Saqlandi.", reply_markup=admin_kb())


@admin.callback_query(F.data == "addcat")
async def addcat(c: CallbackQuery, state: FSMContext):
    await state.set_state(Adm.c_title)
    await c.message.answer("Bo'lim nomini yozing (masalan: PETARDALAR 🧨):", reply_markup=kb([[A_CANCEL]])); await c.answer()


@admin.message(Adm.c_title, F.text)
async def c_title(m: Message, state: FSMContext):
    await state.update_data(title=m.text.strip()[:50])
    await state.set_state(Adm.c_emoji)
    await m.answer("Mahsulotlar uchun emoji yuboring (masalan: 💥):")


@admin.message(Adm.c_emoji, F.text)
async def c_emoji(m: Message, state: FSMContext):
    d = await state.get_data()
    n = await next_id("cat")
    await db.cats.insert_one({"_id": f"c{n}", "title": d["title"], "emoji": m.text.strip()[:4], "order": 100 + n})
    await state.clear()
    await m.answer("✅ Bo'lim qo'shildi.", reply_markup=admin_kb())


@admin.callback_query(F.data.startswith("addp:"))
async def addp(c: CallbackQuery, state: FSMContext):
    await state.set_state(Adm.p_name)
    await state.update_data(cat=c.data.split(":")[1])
    await c.message.answer("Mahsulot nomini yozing:", reply_markup=kb([[A_CANCEL]])); await c.answer()


@admin.message(Adm.p_name, F.text)
async def p_name(m: Message, state: FSMContext):
    await state.update_data(name=m.text.strip()[:60])
    await state.set_state(Adm.p_price)
    await m.answer("Narxini yozing (so'm):")


@admin.message(Adm.p_price, F.text)
async def p_price(m: Message, state: FSMContext):
    v = re.sub(r"\D", "", m.text)
    if not v: return await m.answer("Faqat raqam yozing.")
    d = await state.get_data()
    n = await next_id("prod")
    await db.products.insert_one({"_id": f"p{n}", "cat": d["cat"], "name": d["name"], "price": int(v), "active": True})
    await state.clear()
    await m.answer(f"✅ Qo'shildi: {esc(d['name'])} — {money(int(v))} so'm", reply_markup=admin_kb())


# ---- Foydalanuvchilar ----
@admin.message(F.text == "👥 Foydalanuvchilar")
async def adm_users(m: Message, state: FSMContext):
    await state.clear()
    total = await db.users.count_documents({})
    banned = await db.users.count_documents({"banned": True})
    await m.answer(f"👥 Jami: {total}\n🚫 Banlangan: {banned}", reply_markup=ikb(
        [[("🚫 Ban / Unban (ID)", "ban")], [("📄 Ro'yxatni yuklash (.txt)", "ulist")]]))


@admin.callback_query(F.data == "ulist")
async def ulist(c: CallbackQuery):
    us = await db.users.find().sort("joined", -1).to_list(100000)
    txt = "\n".join(f"{u['_id']} | {u.get('name')} | @{u.get('username')} | bonus {u.get('bonus', 0)} | "
                    f"{'BAN' if u.get('banned') else ''}" for u in us)
    await c.message.answer_document(BufferedInputFile(txt.encode(), "users.txt"))
    await c.answer()


@admin.callback_query(F.data == "ban")
async def ban(c: CallbackQuery, state: FSMContext):
    await state.set_state(Adm.ban)
    await c.message.answer("Foydalanuvchi ID sini yozing:", reply_markup=kb([[A_CANCEL]])); await c.answer()


@admin.message(Adm.ban, F.text)
async def ban_do(m: Message, state: FSMContext):
    if not m.text.strip().isdigit(): return await m.answer("ID raqam bo'lishi kerak.")
    u = await db.users.find_one({"_id": int(m.text)})
    if not u:
        await state.clear(); return await m.answer("Topilmadi.", reply_markup=admin_kb())
    nb = not u.get("banned")
    await db.users.update_one({"_id": u["_id"]}, {"$set": {"banned": nb}})
    await state.clear()
    await m.answer(f"{'🚫 Banlandi' if nb else '✅ Bandan chiqarildi'}: {esc(u.get('name'))}", reply_markup=admin_kb())


# ---- Xabar yuborish (broadcast) ----
@admin.message(F.text == "📢 Xabar yuborish")
async def bc_start(m: Message, state: FSMContext):
    await state.set_state(Adm.bc)
    await m.answer("📢 Barcha foydalanuvchilarga yuboriladigan xabarni yuboring (matn, rasm, video — istalgan):",
                   reply_markup=kb([[A_CANCEL]]))


@admin.message(Adm.bc)
async def bc_get(m: Message, state: FSMContext):
    await state.update_data(chat=m.chat.id, mid=m.message_id)
    await m.answer("Shu xabar hammaga yuborilsinmi?", reply_markup=ikb([[("✅ Yuborish", "bc:yes"), ("❌ Yo'q", "bc:no")]]))


@admin.callback_query(Adm.bc, F.data.startswith("bc:"))
async def bc_go(c: CallbackQuery, state: FSMContext):
    d = await state.get_data()
    await state.clear()
    if c.data.endswith("no"):
        await c.message.edit_text("Bekor qilindi."); return await c.message.answer("👑", reply_markup=admin_kb())
    await c.message.edit_text("⏳ Yuborilmoqda...")
    ok = bad = 0
    async for u in db.users.find({"banned": {"$ne": True}}):
        try:
            await c.bot.copy_message(u["_id"], d["chat"], d["mid"]); ok += 1
        except Exception:
            bad += 1
        await asyncio.sleep(0.05)
    await c.message.answer(f"✅ Yuborildi: {ok}\n❌ Xato: {bad}", reply_markup=admin_kb())


# ---- Bonus berish ----
@admin.message(F.text == "🎁 Bonus berish")
async def bn_start(m: Message, state: FSMContext):
    await state.set_state(Adm.bonus_id)
    await m.answer("Foydalanuvchi ID sini yozing:", reply_markup=kb([[A_CANCEL]]))


@admin.message(Adm.bonus_id, F.text)
async def bn_id(m: Message, state: FSMContext):
    if not m.text.strip().isdigit() or not await db.users.find_one({"_id": int(m.text)}):
        return await m.answer("Bunday foydalanuvchi topilmadi.")
    await state.update_data(uid=int(m.text))
    await state.set_state(Adm.bonus_amt)
    await m.answer("Summani yozing (kamaytirish uchun minus bilan, masalan -5000):")


@admin.message(Adm.bonus_amt, F.text)
async def bn_amt(m: Message, state: FSMContext):
    try: v = int(m.text.replace(" ", ""))
    except ValueError: return await m.answer("Raqam yozing.")
    d = await state.get_data()
    await db.users.update_one({"_id": d["uid"]}, {"$inc": {"bonus": v}})
    await state.clear()
    await m.answer("✅ Bajarildi.", reply_markup=admin_kb())
    try:
        await m.bot.send_message(d["uid"], f"🎁 Bonus balansingiz {'+' if v > 0 else ''}{money(v)} so'mga o'zgardi.")
    except Exception:
        pass


# ---- Sozlamalar ----
FIELDS = {"card": "💳 Karta raqami", "card_type": "🏦 Karta turi", "card_owner": "👤 Karta egasi",
          "phone": "☎️ Telefon", "operator": "✍️ Operator username", "delivery_price": "🚚 Yetkazish narxi",
          "cashback": "♻️ Keshbek %", "about": "ℹ️ Biz haqimizda matni", "photo": "🖼 Start rasmi"}


@admin.message(F.text == "⚙️ Sozlamalar")
async def settings(m: Message, state: FSMContext):
    await state.clear()
    s = await get_settings()
    t = "⚙️ <b>Sozlamalar</b>\n\n" + "\n".join(
        f"{v}: {'bor' if k == 'photo' and s.get(k) else esc(str(s.get(k)))[:40]}" for k, v in FIELDS.items() if k != "about")
    await m.answer(t, reply_markup=ikb([[(v, f"set:{k}")] for k, v in FIELDS.items()]))


@admin.callback_query(F.data.startswith("set:"))
async def set_pick(c: CallbackQuery, state: FSMContext):
    k = c.data.split(":")[1]
    await state.set_state(Adm.setv)
    await state.update_data(key=k)
    await c.message.answer("Rasm yuboring:" if k == "photo" else f"{FIELDS[k]} — yangi qiymatni yozing:",
                           reply_markup=kb([[A_CANCEL]]))
    await c.answer()


@admin.message(Adm.setv)
async def set_save(m: Message, state: FSMContext):
    k = (await state.get_data())["key"]
    if k == "photo":
        if not m.photo: return await m.answer("Rasm yuboring.")
        v = m.photo[-1].file_id
    else:
        if not m.text: return await m.answer("Matn yozing.")
        v = m.text.strip()
        if k in ("delivery_price", "cashback"):
            if not v.isdigit(): return await m.answer("Raqam yozing.")
            v = int(v)
    await db.settings.update_one({"_id": 1}, {"$set": {k: v}}, upsert=True)
    await state.clear()
    await m.answer("✅ Saqlandi.", reply_markup=admin_kb())


# ───────────────────────── Ishga tushirish ─────────────────────────
async def health(_):
    return web.Response(text="ok")


async def main():
    await seed()
    app = web.Application()
    app.router.add_get("/", health)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", 10000))).start()

    bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())
    dp.message.middleware(Mw())
    dp.callback_query.middleware(Mw())
    dp.include_routers(admin, user)
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
