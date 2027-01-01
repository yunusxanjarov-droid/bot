import asyncio, html, json, os, random, re, sqlite3, time
from urllib.parse import urlencode
from urllib.request import urlopen
from types import SimpleNamespace
from pathlib import Path

from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramRetryAfter
from aiogram.filters import Command, CommandStart, CommandObject
from aiogram.types import (
    BufferedInputFile, Message, CallbackQuery,
    MessageReactionUpdated, MessageReactionCountUpdated, PreCheckoutQuery, LabeledPrice, ChatJoinRequest, BotCommand, BotCommandScopeChat,
    InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup
)

BASE = Path(__file__).parent
DB_PATH = Path(os.getenv("DB_PATH") or BASE / "data.db")
print("Baza:", DB_PATH, "(bor)" if DB_PATH.exists() else "(YANGI, bo'sh)")


# ---------------- ZAXIRA (Render bepul tarifi uchun) ----------------
BACKUP_CHAT = os.getenv("BACKUP_CHAT", "").strip()  # yopiq kanal ID (-100...)


def tg_api(method, **params):
    url = f"https://api.telegram.org/bot{os.getenv('BOT_TOKEN', '').strip()}/{method}?{urlencode(params)}"
    with urlopen(url, timeout=30) as r:
        return json.load(r)["result"]


def restore_db():
    """Faqat lokal baza mavjud bo'lmasa, Telegram zaxirasidan tiklaydi."""
    # Muhim: har safar bot qayta ishga tushganda eski backupni ustidan yozish
    # yangi foydalanuvchilarni yo'qotib, statistikani kamaytirib yuborardi.
    if DB_PATH.exists() and DB_PATH.stat().st_size > 0:
        print(f"Mavjud baza saqlandi, backup bilan almashtirilmadi: {DB_PATH}")
        return

    if not BACKUP_CHAT:
        print("DIQQAT: BACKUP_CHAT yo'q, baza zaxiralanmaydi!")
        return
    pinned = tg_api("getChat", chat_id=BACKUP_CHAT).get("pinned_message")
    if not pinned:
        print("Zaxira hali yo'q, hozirgi baza ishlatiladi.")
        return
    doc = pinned.get("document")
    if not doc or not doc.get("file_name", "").endswith(".db"):
        raise RuntimeError("Zaxira kanalida boshqa xabar qadalgan. Oxirgi data.db faylini qayta qadang.")
    path = tg_api("getFile", file_id=doc["file_id"])["file_path"]
    with urlopen(f"https://api.telegram.org/file/bot{os.getenv('BOT_TOKEN', '').strip()}/{path}", timeout=60) as r:
        data = r.read()
    DB_PATH.write_bytes(data)
    print(f"Baza zaxiradan tiklandi ({len(data)} bayt)")


restore_db()
db = sqlite3.connect(DB_PATH)
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS channels(id INTEGER PRIMARY KEY, title TEXT, need_sub INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS contests(id INTEGER PRIMARY KEY, kind TEXT, chat INTEGER, owner INTEGER,
  msg INTEGER, active INTEGER DEFAULT 1, winners INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS players(id INTEGER PRIMARY KEY, contest INTEGER, user INTEGER, name TEXT,
  link TEXT, bonus INTEGER DEFAULT 0, UNIQUE(contest, user));
CREATE TABLE IF NOT EXISTS votes(contest INTEGER, voter INTEGER, player INTEGER, UNIQUE(contest, voter));
CREATE TABLE IF NOT EXISTS comment_votes(contest INTEGER, voter INTEGER, player INTEGER, UNIQUE(contest, voter));
CREATE TABLE IF NOT EXISTS verified(user INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS sponsors(chat INTEGER, sponsor INTEGER, username TEXT, UNIQUE(chat, sponsor));
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT, username TEXT DEFAULT '', ref INTEGER,
  ref_claimed INTEGER DEFAULT 0, balance INTEGER DEFAULT 0, ref_count INTEGER DEFAULT 0, banned INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS bot_gates(chat_id INTEGER PRIMARY KEY, username TEXT, title TEXT, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS bot_admins(user_id INTEGER PRIMARY KEY, rank TEXT DEFAULT 'kichik', added_by INTEGER);
CREATE TABLE IF NOT EXISTS shop_orders(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, item TEXT, price INTEGER, created INTEGER);
CREATE TABLE IF NOT EXISTS shop_discounts(code TEXT PRIMARY KEY, percent INTEGER DEFAULT 0, expires INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS promocodes(code TEXT PRIMARY KEY, item TEXT, max_uses INTEGER, used_count INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS promo_uses(code TEXT, user_id INTEGER, UNIQUE(code, user_id));
""")

for col, tbl in [
    ("prize TEXT DEFAULT ''", "contests"),
    ("ends INTEGER DEFAULT 0", "contests"),
    ("rules TEXT DEFAULT ''", "contests"),
    ("started INTEGER DEFAULT 0", "contests"),
    ("max_players INTEGER DEFAULT 0", "contests"),
    ("custom_text TEXT DEFAULT ''", "contests"),
    ("custom_media TEXT DEFAULT ''", "contests"),
    ("custom_media_type TEXT DEFAULT ''", "contests"),
    ("username TEXT DEFAULT ''", "players"),
    ("post_msg INTEGER DEFAULT 0", "players"),
    ("reactions INTEGER DEFAULT 0", "players"),
    ("stars INTEGER DEFAULT 0", "players"),
    ("comments INTEGER DEFAULT 0", "players"),
    ("attempt INTEGER DEFAULT 1", "players"),
    ("username TEXT DEFAULT ''", "users"),
    ("ref_claimed INTEGER DEFAULT 0", "users"),
    ("balance INTEGER DEFAULT 0", "users"),
    ("ref_count INTEGER DEFAULT 0", "users"),
    ("banned INTEGER DEFAULT 0", "users"),
]:
    try:
        db.execute(f"ALTER TABLE {tbl} ADD COLUMN {col}")
    except sqlite3.OperationalError:
        pass

try:
    db.execute("ALTER TABLE users ADD COLUMN lang TEXT DEFAULT ''")
except sqlite3.OperationalError:
    pass
try:
    db.execute("ALTER TABLE players ADD COLUMN tg_stars INTEGER DEFAULT 0")
    db.execute("UPDATE players SET tg_stars=stars")
    db.commit()
except sqlite3.OperationalError:
    pass

db.execute("CREATE TABLE IF NOT EXISTS threads(chat INTEGER, msg INTEGER, channel INTEGER, post INTEGER, UNIQUE(chat, msg))")

db.execute("CREATE TABLE IF NOT EXISTS join_requests(chat INTEGER, user INTEGER, UNIQUE(chat, user))")

try:
    db.execute("ALTER TABLE users ADD COLUMN ref_paid INTEGER DEFAULT 0")
    db.execute("UPDATE users SET ref_paid=300 WHERE ref_claimed=1")  # eski referallar 300 dan berilgan
    db.commit()
except sqlite3.OperationalError:
    pass
try:
    db.execute("ALTER TABLE users ADD COLUMN last_seen INTEGER DEFAULT 0")
except sqlite3.OperationalError:
    pass
try:
    db.execute("ALTER TABLE shop_orders ADD COLUMN status TEXT DEFAULT 'pending'")
except sqlite3.OperationalError:
    pass
try:
    db.execute("ALTER TABLE promocodes ADD COLUMN som_amount INTEGER DEFAULT 0")
except sqlite3.OperationalError:
    pass
db.execute("CREATE TABLE IF NOT EXISTS known_chats(id INTEGER PRIMARY KEY, title TEXT DEFAULT '', chat_type TEXT DEFAULT '')")
db.execute("CREATE TABLE IF NOT EXISTS star_donations(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, amount INTEGER, created INTEGER)")
db.execute("CREATE TABLE IF NOT EXISTS money_donations(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, amount INTEGER, created INTEGER)")

ADMIN_PASS = "2008238431"
OWNER_IDS = {int(x) for x in os.getenv("OWNER_IDS", "").split(",") if x.strip().isdigit()}
ORDER_ADMIN_USERNAMES = ("vmzhs", "crypto_saiier")
ADMIN_BUTTON_IDS = {6697359882, 8063457013, 8831181907}
db.execute("INSERT OR IGNORE INTO bot_admins(user_id,rank,added_by) VALUES(?,?,?)", (8831181907, "kotta", 0))
db.commit()
RANK_LEVEL = {"kichik": 1, "orta": 2, "kotta": 3, "owner": 4}

REF_BONUS = 500
SHOP_ITEMS = {
    "bear15": ("🧸 15 stars", 3000),
    "heart15": ("💝 15 stars", 3000),
    "gift25": ("🎁 25 stars", 5000),
    "rose25": ("🌹 25 stars", 5000),
    "cake50": ("🎂 50 stars", 10000),
    "bouquet50": ("💐 50 stars", 10000),
    "rocket50": ("🚀 50 stars", 10000),
    "gem100": ("💎 100 stars", 20000),
    "trophy100": ("🏆 100 stars", 20000),
    "ring100": ("💍 100 stars", 20000),
}

dp = Dispatcher()
pending = set()
last_count = {}
pending_players = set()
states = {}
authed_ap = set()
BOT_NAME = ""
TITLES = {"nft": "💎 NFT BATTLE", "vote": "🙋 OVOZLI BATTLE", "random": "🎁 RANDOM KONKURS"}
OWNER = "@Vmzhs"
ADMINS = "@Vmzhs, @Crypto_saIIer"
STARS_GROUP = "@stars_yechish"

REACTION_PTS = 1
COMMENT_PTS = 3
STAR_PTS = 5
MAX_REACTIONS = 300
MAX_COMMENTS = 300
MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


def q(sql, *args):
    cur = db.execute(sql, args)
    db.commit()
    return cur


def one(sql, *args):
    return db.execute(sql, args).fetchone()


def many(sql, *args):
    return db.execute(sql, args).fetchall()


def count(sql, *args):
    return one("SELECT COUNT(*) FROM " + sql, *args)[0]


def b(text, data=None, url=None, style=None):
    return Btn(text=text, callback_data=data, url=url, style=style)


def get_rank(uid: int) -> str:
    if uid in OWNER_IDS:
        return "owner"
    r = one("SELECT rank FROM bot_admins WHERE user_id=?", uid)
    rank = r["rank"] if r else "none"
    if uid in ADMIN_BUTTON_IDS and RANK_LEVEL.get(rank, 0) < RANK_LEVEL["kotta"]:
        return "kotta"
    return rank


def has_rank(uid: int, need: str) -> bool:
    return RANK_LEVEL.get(get_rank(uid), 0) >= RANK_LEVEL[need]


def is_banned(uid: int) -> bool:
    r = one("SELECT banned FROM users WHERE id=?", uid)
    return bool(r and r["banned"])


def get_order_admins() -> set[int]:
    ids = set(OWNER_IDS)
    placeholders = ",".join("?" for _ in ORDER_ADMIN_USERNAMES)
    for row in many(f"SELECT id FROM users WHERE LOWER(username) IN ({placeholders})", *ORDER_ADMIN_USERNAMES):
        ids.add(int(row["id"]))
    return ids


async def fetch_username(bot, uid: int) -> str:
    try:
        ch = await bot.get_chat(uid)
        uname = (ch.username or "").lstrip("@").lower()
        q("UPDATE users SET username=? WHERE id=?", uname, uid)
        return uname
    except Exception:
        row = one("SELECT username FROM users WHERE id=?", uid)
        return (row["username"] or "").lstrip("@").lower() if row else ""


def get_discount(code: str) -> int:
    row = one("SELECT percent, expires FROM shop_discounts WHERE code=?", code)
    if not row:
        return 0
    now = int(time.time())
    if row["expires"] and row["expires"] <= now:
        q("DELETE FROM shop_discounts WHERE code=?", code)
        return 0
    return int(row["percent"])


def item_price(code: str) -> tuple[int, int]:
    _, base_price = SHOP_ITEMS[code]
    pct = max(get_discount(code), get_discount("all"))
    final_price = max(0, round(base_price * (100 - pct) / 100))
    return final_price, pct


def record_chat(chat):
    if chat and chat.type in ("group", "supergroup", "channel"):
        q(
            "INSERT OR REPLACE INTO known_chats(id, title, chat_type) VALUES(?,?,?)",
            chat.id, (chat.title or "")[:120], chat.type
        )


def all_admin_chat_ids() -> list[int]:
    ids = set()
    for sql in (
        "SELECT id FROM known_chats",
        "SELECT id FROM channels",
        "SELECT chat_id AS id FROM bot_gates",
        "SELECT sponsor AS id FROM sponsors",
        "SELECT chat AS id FROM threads",
    ):
        for row in many(sql):
            if row["id"]:
                ids.add(int(row["id"]))
    return list(ids)


def menu(uid: int | None = None):
    rows = [
        [b("💎 NFT battle yaratish", "new:nft", style="primary"), b("📂 Mening NFT battlelarim", "my:nft", style="primary")],
        [b("🙋 Battle yaratish", "new:vote", style="primary"), b("📋 Mening ovoz battlelarim", "my:vote", style="primary")],
        [b("➕ Konkurs yaratish", "new:random", style="primary"), b("🔮 Mening konkurslarim", "my:random", style="primary")],
        [b("🔗 Referal", "ref_menu", style="success"), b("🏆 Toplar", "tops_menu", style="success")],
        [b("🏪 Do'kon", "shop", style="success"), b("🎟 Promocode", "promo_use", style="success")],
        [b("👤 Profil / Balans", "link", style="primary"), b("⚙️ Sozlamalar", "settings", style="primary")],
        [b("🏁 NFT battleni tugatish", "endnft", style="danger"), b("📊 Statistika", "stats", style="primary")],
        [b("ℹ️ Yordam", "help", style="primary"), b("🌐 Til", "lang_menu", style="success")],
    ]
    if uid in ADMIN_BUTTON_IDS:
        rows.append([b("🛡 Admin Panel", "apanel_open", style="danger")])
    return Markup(inline_keyboard=rows)


def apanel_kb(rank: str):
    lvl = RANK_LEVEL.get(rank, 0)
    rows = [
        [b("📊 Statistika", "ap:stats", style="primary"), b("📣 Anons", "ap:anons", style="primary")],
        [b("➕ Ball qo'shish", "ap:pt_add", style="success"), b("➖ Ball ayirish", "ap:pt_sub", style="danger")],
        [b("💵 Balans +/-", "ap:bal_edit", style="success"), b("✏️ Ref tahrir", "ap:ref_edit", style="primary")],
        [b("🏆 Top 5", "ap:top:5", style="primary"), b("🥇 Top 10", "ap:top:10", style="primary")],
        [b("👥 Referal Top", "ap:reftop", style="success"), b("🏷 Chegirma", "ap:disc", style="success")],
        [b("🎟 Promo yaratish", "ap:promo_new", style="success"), b("🔍 Kim kimni chaqirdi", "ap:ref_list:0", style="primary")],
        [b("⭐ Stars hisobot", "ap:stars_stats", style="primary"), b("🎟 Promo hisobot", "ap:promo_list", style="primary")],
    ]
    if lvl >= 2:
        rows.append([b("🚪 Kirish kanallari", "ap:gates", style="primary"), b("📋 Faol konkurslar", "ap:contests", style="primary")])
    if lvl >= 3:
        rows.append([b("📢 Guruh/kanallarga anons", "ap:chat_anons", style="primary")])
        rows.append([b("👮 Adminlar", "ap:admins", style="primary"), b("👤 User boshqaruv", "ap:user", style="danger")])
        rows.append([b("💾 Baza zaxira", "ap:backup", style="success")])
    rows.append([b("⬅️ Asosiy menyu", "back")])
    return Markup(inline_keyboard=rows)


WELCOME = ("🔥 <b>NFT Battle o'tkazmoqchimisiz?</b>\n\n"
           "Bot orqali kanalingizda NFT battle, ovozli battle yoki random konkurs o'tkazing.\n\n"
           "📌 Botni kanalingizga admin qiling va tugmani tanlang.\n\n🚀 Sinab ko'ring!")

BACK = "⬅️ Orqaga"


def back(*rows):
    return Markup(inline_keyboard=[*rows, [b(BACK, "back")]])


def add_bot():
    return [b("➕ Botni kanalga qo'shish", style="success",
              url=f"https://t.me/{BOT_NAME}?startchannel&admin=post_messages+edit_messages+delete_messages+invite_users")]


ASK_CHANNEL = ("📣 <i>Battle o'tkazmoqchi bo'lgan kanalingiz havolasini yuboring</i>\n\n"
               "• @kanal_nomi yoki https://t.me/kanal_nomi\n"
               "• Yopiq kanal bo'lsa — kanaldan bitta postni shu yerga forward qiling.\n\n"
               "❌ Bekor: /cancel")

EMPTY = {"nft": "📂 Sizda faol NFT battle yo'q.",
         "vote": "Sizda hali ovozli battle yo'q.",
         "random": "🔮 Sizda hali konkurs yo'q."}

HELP = ("ℹ️ <b>Yordam</b>\n\n"
        f"💎 NFT battle — Reaksiya ({REACTION_PTS} ball, limit {MAX_REACTIONS}), "
        f"Komment ({COMMENT_PTS} ball, limit {MAX_COMMENTS}, kishi boshiga 1 marta), "
        f"Stars ({STAR_PTS} ball, VIP cheklovsiz).\n"
        f"👥 Referal: tasdiqlangan obunadan keyin +{REF_BONUS} so'm.\n"
        "<b>Buyruqlar:</b> /top5 /top10 /tugat /top /export /ochir /qayta /homiy /cancel\n\n"
        f"👑 Adminlar: {ADMINS}\n🐞 Xatolar: {OWNER}")


# ---------------- TIL ----------------
LANGS = {"uz": "🇺🇿 O'zbekcha", "cyr": "🇺🇿 Ўзбекча", "ru": "🇷🇺 Русский", "en": "🇬🇧 English"}
PICK_LANG = "🌐 Tilni tanlang / Тилни танланг / Выберите язык / Choose a language"

# o'zbekcha bo'lak | ruscha | inglizcha
TR_RAW = """
🔥 <b>NFT Battle o'tkazmoqchimisiz?</b>|🔥 <b>Хотите провести NFT Battle?</b>|🔥 <b>Want to run an NFT Battle?</b>
Bot orqali kanalingizda NFT battle, ovozli battle yoki random konkurs o'tkazing.|Проводите в своём канале NFT-батл, батл с голосованием или случайный розыгрыш.|Run an NFT battle, voting battle or random giveaway in your channel.
📌 Botni kanalingizga admin qiling va tugmani tanlang.|📌 Сделайте бота админом канала и нажмите кнопку.|📌 Make the bot a channel admin and pick a button.
🚀 Sinab ko'ring!|🚀 Попробуйте!|🚀 Try it!
💎 NFT battle yaratish|💎 Создать NFT-батл|💎 Create NFT battle
📂 Mening NFT battlelarim|📂 Мои NFT-батлы|📂 My NFT battles
🙋 Battle yaratish|🙋 Создать батл|🙋 Create battle
📋 Mening ovoz battlelarim|📋 Мои батлы с голосованием|📋 My voting battles
➕ Konkurs yaratish|➕ Создать конкурс|➕ Create giveaway
🔮 Mening konkurslarim|🔮 Мои конкурсы|🔮 My giveaways
🔗 Referal havolangiz:|🔗 Ваша реферальная ссылка:|🔗 Your referral link:
🔗 <b>Referal menyu</b>|🔗 <b>Реферальное меню</b>|🔗 <b>Referral menu</b>
🔗 Referal|🔗 Рефералы|🔗 Referral
🏪 Do'kon|🏪 Магазин|🏪 Shop
<b>Do'kon</b>|<b>Магазин</b>|<b>Shop</b>
🎟 Promocode ni kiriting:|🎟 Введите промокод:|🎟 Enter the promo code:
🎟 Promocode|🎟 Промокод|🎟 Promo code
👤 Profil / Balans|👤 Профиль / Баланс|👤 Profile / Balance
⚙️ Sozlamalar|⚙️ Настройки|⚙️ Settings
🌐 Til|🌐 Язык|🌐 Language
🏁 NFT battleni tugatish|🏁 Завершить NFT-батл|🏁 End NFT battle
📊 Statistika|📊 Статистика|📊 Statistics
ℹ️ Yordam|ℹ️ Помощь|ℹ️ Help
<b>Yordam</b>|<b>Помощь</b>|<b>Help</b>
⬅️ Orqaga|⬅️ Назад|⬅️ Back
🔄 Yangilash|🔄 Обновить|🔄 Refresh
➕ Botni kanalga qo'shish|➕ Добавить бота в канал|➕ Add bot to channel
Botdan foydalanish uchun quyidagi kanallarga obuna bo'ling va tasdiqlang:|Чтобы пользоваться ботом, подпишитесь на каналы и подтвердите:|Subscribe to these channels and confirm to use the bot:
Hali barcha kanallarga obuna bo'lmadingiz.|Вы ещё не подписались на все каналы.|You haven't joined all the channels yet.
Bot bu kanaldagi obunani tekshira olmayapti (bot kanalda admin emas):|Бот не может проверить подписку (он не админ в канале):|The bot can't check membership (it isn't an admin there):
✅ Tasdiqlash|✅ Подтвердить|✅ Confirm
📣 <i>Battle o'tkazmoqchi bo'lgan kanalingiz havolasini yuboring</i>|📣 <i>Отправьте ссылку на канал для батла</i>|📣 <i>Send the link to your channel</i>
• @kanal_nomi yoki https://t.me/kanal_nomi|• @имя_канала или https://t.me/имя_канала|• @channel_name or https://t.me/channel_name
• Yopiq kanal bo'lsa — kanaldan bitta postni shu yerga forward qiling.|• Для закрытого канала перешлите сюда любой пост из него.|• For a private channel, forward one of its posts here.
❌ Bekor: /cancel|❌ Отмена: /cancel|❌ Cancel: /cancel
Kanal topilmadi.|Канал не найден.|Channel not found.
Siz yoki bot kanalda admin emassiz.|Вы или бот не админ в канале.|You or the bot aren't an admin of the channel.
Nechta o'rin (g'olib) bo'lsin? (Masalan: 5)|Сколько призовых мест? (Например: 5)|How many winners? (e.g. 5)
1 dan 50 gacha son yozing.|Введите число от 1 до 50.|Enter a number from 1 to 50.
-o'ringa qanaqa sovg'a berilsin?|-е место: какой приз?|: what is the prize for this place?
Sovrin nima? (yo'q bo'lsa - yozing)|Какой приз? (если нет — напишите -)|What is the prize? (send - if none)
Nechta odam kirganda konkurs STOP bo'lsin? (Masalan: 50)|При скольких участниках остановить конкурс? (Например: 50)|Stop the giveaway at how many participants? (e.g. 50)
1 dan 10000 gacha son yozing.|Введите число от 1 до 10000.|Enter a number from 1 to 10000.
Qo'shimcha shartlar bo'lsa yozing. Yo'q bo'lsa: -|Напишите дополнительные условия. Если нет: -|Send extra rules, or - if none.
2000 belgigacha yozing.|Не больше 2000 символов.|2000 characters at most.
Qachon tugasin? Format <b>kun:soat:minut</b> (masalan: 1:12:0 yoki 0:0:0 = qo'lda)|Когда завершить? Формат <b>дни:часы:минуты</b> (например: 1:12:0, а 0:0:0 = вручную)|When should it end? Format <b>days:hours:minutes</b> (e.g. 1:12:0; 0:0:0 = manually)
Noto'g'ri format. Masalan: 2:0:0 (2 kun) yoki 0:5:30 yoki 0:0:0|Неверный формат. Например: 2:0:0 (2 дня), 0:5:30 или 0:0:0|Wrong format. E.g. 2:0:0 (2 days), 0:5:30 or 0:0:0
Post chiqmadi. Botga post yozish huquqini bering.|Пост не опубликован. Дайте боту право публиковать.|Couldn't post. Give the bot permission to post.
Tayyor ✅ Kanalga joylandi|Готово ✅ Опубликовано в канале|Done ✅ Posted to the channel
✅ Tabriklaymiz, siz konkursga qo'shildingiz!|✅ Поздравляем, вы участвуете в конкурсе!|✅ You've joined the contest!
Bu konkurs tugagan yoki topilmadi.|Конкурс завершён или не найден.|This contest has ended or doesn't exist.
Avval kanal va homiylarga obuna bo'ling.|Сначала подпишитесь на канал и спонсоров.|Join the channel and sponsors first.
Siz bu konkursda allaqachon qatnashyapsiz ✅|Вы уже участвуете ✅|You're already in ✅
Ishtirokchilar limiti to'ldi, konkurs yakunlandi.|Лимит участников заполнен, конкурс завершён.|The contest is full and has ended.
🤖 Robot emasligingizni tasdiqlang:|🤖 Подтвердите, что вы не робот:|🤖 Confirm you're not a robot:
✅ Tasdiqlandi. Kanalga qaytib, ovoz bering.|✅ Подтверждено. Вернитесь в канал и голосуйте.|✅ Verified. Go back to the channel and vote.
Bekor qilindi.|Отменено.|Cancelled.
⛔ Siz botdan bloklangansiz.|⛔ Вы заблокированы в боте.|⛔ You are blocked.
⛔ Siz bloklangansiz.|⛔ Вы заблокированы.|⛔ You are blocked.
⛔ Bu tugma faqat kanal adminlari uchun.|⛔ Только для админов канала.|⛔ Channel admins only.
❌ Bunday promocode topilmadi.|❌ Промокод не найден.|❌ Promo code not found.
⚠️ Promocode tugadi.|⚠️ Промокод закончился.|⚠️ This promo code is used up.
❌ Siz bu promocodedan allaqachon foydalangansiz.|❌ Вы уже использовали этот промокод.|❌ You've already used this code.
✅ Promocode qabul qilindi!|✅ Промокод принят!|✅ Promo code accepted!
🎁 Sovg'a:|🎁 Подарок:|🎁 Gift:
Agar spam bo'lsangiz|Если у вас спам-ограничение, вступите в группу|If you're spam-limited, join
guruhga qo'shilib,|, отметьте|, tag
ni atmetka qilib|и напишите|and write
deb yozing.|.|.
Adminlar ko'rib tasdiqlagandan keyin balansingizga avtomatik stars tushadi!|После проверки админами вы получите Stars.|You'll get the Stars after admins approve.
👥 Taklif qilinganlar:|👥 Приглашено:|👥 Invited:
💰 Yig'ilgan summa:|💰 Накоплено:|💰 Earned:
Havola:|Ссылка:|Link:
🏆 Ref Top|🏆 Топ рефералов|🏆 Top referrers
👥 Hali referal top yo'q.|👥 Топа пока нет.|👥 No top yet.
Referallar</b>|Рефералы</b>|Referrals</b>
👤 <b>Profilingiz</b>|👤 <b>Ваш профиль</b>|👤 <b>Your profile</b>
Balansingiz:|Ваш баланс:|Your balance:
Balans:|Баланс:|Balance:
👥 Referallar:|👥 Рефералы:|👥 Referrals:
tasdiqlangan obunadan|за подтверждённую подписку|per confirmed subscription
so'm/referal|сум за реферала|UZS per referral
🎉 Yangi tasdiqlangan referal|🎉 Новый подтверждённый реферал|🎉 New confirmed referral
Balansingizga|На ваш баланс|Your balance got
qo'shildi.|зачислено.|.
⚠️ Referalingiz|⚠️ Ваш реферал|⚠️ Your referral
kanaldan chiqib ketdi. Balansingizdan|вышел из канала. С баланса|left the channel. From your balance
qaytarib olindi.|списано.|was taken back.
15 stars ayiqcha|мишка за 15 stars|15-star teddy bear
Mahsulot topilmadi.|Товар не найден.|Item not found.
❌ Balans yetarli emas|❌ Недостаточно средств|❌ Not enough balance
🛒 Sotib olishni tasdiqlaysizmi?|🛒 Подтвердить покупку?|🛒 Confirm the purchase?
Narxi:|Цена:|Price:
✅ Ha, sotib olaman|✅ Да, купить|✅ Yes, buy
❌ Yo'q, bekor|❌ Нет, отмена|❌ No, cancel
Narx o'zgardi, qaytadan tanlang.|Цена изменилась, выберите заново.|The price changed, choose again.
✅ Xarid qilindi:|✅ Куплено:|✅ Purchased:
so'm|сум|UZS
🟢 24 soatda faol:|🟢 Активны за 24 часа:|🟢 Active in 24h:
📅 7 kunda faol:|📅 Активны за 7 дней:|📅 Active in 7 days:
📣 Kanallar:|📣 Каналы:|📣 Channels:
👥 Userlar:|👥 Пользователи:|👥 Users:
📂 Sizda faol NFT battle yo'q.|📂 У вас нет активных NFT-батлов.|📂 You have no active NFT battles.
Sizda hali ovozli battle yo'q.|У вас нет батлов с голосованием.|You have no voting battles yet.
🔮 Sizda hali konkurs yo'q.|🔮 У вас нет конкурсов.|🔮 You have no giveaways yet.
Faol konkurslar:|Активные конкурсы:|Active contests:
 tugatish| завершить| end
Yakunlandi 🏁|Завершено 🏁|Ended 🏁
❌ Bot admin bo'lgan kanal topilmadi.|❌ Нет канала, где бот админ.|❌ No channel where the bot is admin.
Kanalni tanlang:|Выберите канал:|Choose a channel:
Topilmadi yoki siz admin emassiz.|Не найдено или вы не админ.|Not found, or you're not an admin.
Siz admin emassiz.|Вы не админ.|You're not an admin.
Admin emassiz.|Вы не админ.|You're not an admin.
Battle tugagan.|Батл завершён.|The battle is over.
battle tugatilsinmi?|батл завершить?|battle: end it?
Ha, tugatish|Да, завершить|Yes, end it
Yozing: o'rin tur soni (masalan: 1 s 2 yoki 1 10)|Напишите: место тип число (например: 1 s 2 или 1 10)|Send: place type amount (e.g. 1 s 2 or 1 10)
Masalan: 1 s 2 yoki 1 10|Например: 1 s 2 или 1 10|E.g. 1 s 2 or 1 10
Ball qo'shildi ✅|Баллы добавлены ✅|Points added ✅
Mumkin emas.|Невозможно.|Not allowed.
O'z kanaliga obuna shart|Обязательна подписка на канал|Channel subscription required
ni olib tashlash|убрать| remove
➕ Majburiy kanal qo'shish|➕ Добавить обязательный канал|➕ Add required channel
Majburiy kanal @nomini yoki zayavka havolasini yuboring:|Отправьте @имя канала или ссылку с заявкой:|Send the channel @username or a join-request link:
Endi o'sha yopiq kanaldan bitta postni shu yerga forward qiling.|Теперь перешлите сюда пост из этого закрытого канала.|Now forward a post from that private channel here.
Bot kanalda admin bo'lishi va taklif qilish (invite users) huquqiga ega bo'lishi shart.|Бот должен быть админом с правом приглашать.|The bot must be an admin with the invite users right.
Kanal aniqlanmadi. Botni admin qilib, kanaldan post forward qiling (/cancel).|Канал не определён. Сделайте бота админом и перешлите пост (/cancel).|Channel not recognised. Make the bot an admin and forward a post (/cancel).
Botni kanalga admin qiling.|Сделайте бота админом канала.|Make the bot a channel admin.
Topilmadi.|Не найдено.|Not found.
👥 Referal: tasdiqlangan obunadan keyin|👥 Реферал: после подтверждения подписки|👥 Referral: after a confirmed subscription
<b>Buyruqlar:</b>|<b>Команды:</b>|<b>Commands:</b>
👑 Adminlar:|👑 Админы:|👑 Admins:
🐞 Xatolar:|🐞 Ошибки:|🐞 Bugs:
⚠️ Kanalga muhokama guruhi ulanmagan, kommentlar hisoblanmaydi.|⚠️ К каналу не привязана группа обсуждения, комментарии не считаются.|⚠️ No discussion group is linked, so comments won't count.
⚠️ Bot muhokama guruhida admin emas, kommentlar hisoblanmaydi.|⚠️ Бот не админ в группе обсуждения, комментарии не считаются.|⚠️ The bot isn't an admin in the discussion group, so comments won't count.
NFT battle — Reaksiya|NFT-батл — реакция|NFT battle — reaction
Komment|комментарий|comment
kishi boshiga 1 marta|1 раз от человека|once per person
VIP cheklovsiz|VIP без лимита|VIP unlimited
 ball, limit| балл., лимит| pt, limit
 ball| балл.| pt
"""
TR = sorted((line.split("|") for line in TR_RAW.strip("\n").splitlines()), key=lambda r: -len(r[0]))
TR_RE = re.compile("|".join(re.escape(r[0]) for r in TR))
TR_MAP = {r[0]: r for r in TR}

KEEP = r"<[^>]+>|https?://\S+|@\w+|/\w+|NFT|VIP|STOP|Stars|stars"
PAIRS = {"o'": "ў", "g'": "ғ", "sh": "ш", "ch": "ч", "yo": "ё", "yu": "ю", "ya": "я", "ye": "е"}
LETTERS = dict(zip("abdefghijklmnopqrstuvxyz'", "абдефгҳижклмнопқрстувхйзъ"))


def cyrillic(text):
    def conv(match):
        s = match.group(0)
        if re.fullmatch(KEEP, s):
            return s
        low = s.lower()
        if low in PAIRS:
            r = PAIRS[low]
        elif low == "e" and (match.start() == 0 or not match.string[match.start() - 1].isalpha()):
            r = "э"
        else:
            r = LETTERS.get(low, s)
        return r.upper() if s[0].isupper() else r
    text = text.replace("Promocode", "Промокод").replace("promocode", "промокод")
    return re.sub(KEEP + r"|[oOgG]'|[sScC][hH]|[yY][oOuUaAeE]|[A-Za-z']", conv, text)


def translate(text, lang):
    if lang == "cyr":
        return TR_RE.sub(lambda m: cyrillic(m.group(0)), text)
    col = {"ru": 1, "en": 2}[lang]
    return TR_RE.sub(lambda m: TR_MAP[m.group(0)][col], text)


async def lang_middleware(make_request, bot, method):
    chat = getattr(method, "chat_id", None)
    if isinstance(chat, int) and chat > 0:  # faqat shaxsiy chat, kanal postlari o'zgarmaydi
        row = one("SELECT lang FROM users WHERE id=?", chat)
        lang = row["lang"] if row else ""
        kb = getattr(method, "reply_markup", None)
        buttons_ = [x for line in getattr(kb, "inline_keyboard", []) for x in line]
        is_admin_panel = any((x.callback_data or "").startswith(("ap:", "ord_ok:", "ord_no:")) for x in buttons_)
        if lang in ("cyr", "ru", "en") and not is_admin_panel:
            upd = {}
            if getattr(method, "text", None) not in (None, PICK_LANG):
                upd["text"] = translate(method.text, lang)
            if buttons_:
                upd["reply_markup"] = Markup(inline_keyboard=[
                    [x.model_copy(update={"text": translate(x.text, lang)}) for x in line]
                    for line in kb.inline_keyboard])
            method = method.model_copy(update=upd)
    return await make_request(bot, method)


def lang_kb():
    return Markup(inline_keyboard=[[b(name, f"lang:{code}", style="primary")] for code, name in LANGS.items()])


@dp.callback_query(F.data.startswith("lang:"))
async def set_lang(cq: CallbackQuery):
    code = cq.data[5:]
    await cq.answer()
    if code not in LANGS or cq.message.chat.type != "private":
        return
    register_user(cq.from_user)
    q("UPDATE users SET lang=? WHERE id=?", code, cq.from_user.id)
    try:
        await cq.bot.set_my_commands(commands(code), scope=BotCommandScopeChat(chat_id=cq.from_user.id))
    except Exception as e:
        print("Menyu o'rnatilmadi:", e)
    step, arg = states.pop(cq.from_user.id, (None, ""))
    msg = cq.message.model_copy(update={"from_user": cq.from_user}).as_(cq.bot)
    await proceed(msg, arg if step == "pending_start" else "")


def player_score_expr():
    return (
        f"p.bonus + (MIN(p.reactions, {MAX_REACTIONS}) * {REACTION_PTS}) "
        f"+ (p.stars * {STAR_PTS}) "
        f"+ (MIN(p.comments, {MAX_COMMENTS}) * {COMMENT_PTS}) "
        f"+ (SELECT COUNT(*) FROM votes v WHERE v.player=p.id)"
    )


def players(cid):
    return many(f"""SELECT p.*, {player_score_expr()} AS score
                    FROM players p WHERE contest=? ORDER BY score DESC, p.id""", cid)


def prize_list(prize_text):
    return [line.strip() for line in (prize_text or "").splitlines() if line.strip()]


def medal(i):
    return MEDALS.get(i, f"{i}.")


def when(ts):
    return time.strftime("%d.%m.%Y %H:%M", time.localtime(ts))


def parse_dhm(raw: str):
    parts = raw.strip().split(":")
    if len(parts) != 3 or not all(x.isdigit() for x in parts):
        return None
    d, h, m = map(int, parts)
    total = d * 86400 + h * 3600 + m * 60
    if total > 365 * 86400:
        return None
    return total


def fmt_dhm(sec: int) -> str:
    if sec <= 0:
        return "0:0:0"
    d, rem = divmod(sec, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    return f"{d}k {h}s {m}m"


def score_of(p):
    return next((x["score"] for x in players(p["contest"]) if x["id"] == p["id"]), 0)


def participant_kb(p):
    c = one("SELECT kind, active FROM contests WHERE id=?", p["contest"])
    if not c or c["kind"] != "vote" or not c["active"]:
        return None
    return Markup(inline_keyboard=[[b(f"Ovoz berish ({score_of(p)})", f"vote:{p['id']}")]])


def participant_card_text(p):
    uname = f" (@{p['username']})" if p["username"] else ""
    r_cnt = min(p["reactions"], MAX_REACTIONS)
    c_cnt = min(p["comments"], MAX_COMMENTS)
    total = p["bonus"] + r_cnt * REACTION_PTS + p["stars"] * STAR_PTS + c_cnt * COMMENT_PTS
    c = one("SELECT kind FROM contests WHERE id=?", p["contest"])
    if c and c["kind"] == "vote":
        num = count("players WHERE contest=? AND id<=?", p["contest"], p["id"])
        return (
            f"🔢 <b>№ {num}</b>\n"
            f"👤 <i>{html.escape(p['name'])}{html.escape(uname)}</i>\n"
            f"👍 <b>Ovozlar: {score_of(p)}</b>"
        )
    title = "NFT BATTLE"
    return (
        f"{title}\n"
        f"👤 Ishtirokchi: {html.escape(p['name'])}{html.escape(uname)} ({p['attempt']}-marta)\n\n"
        f"👍 Reaksiyalar: {r_cnt}/{MAX_REACTIONS} ({r_cnt * REACTION_PTS} ball)\n"
        f"💬 Kommentlar: {c_cnt}/{MAX_COMMENTS} ({c_cnt * COMMENT_PTS} ball)\n"
        f"⭐ Stars (VIP): {p['stars']} ({p['stars'] * STAR_PTS} ball)\n\n"
        f"📊 Jami ball: <b>{total}</b>"
    )


def nft_post(c, pcount):
    cid = c["id"]
    prizes = prize_list(c["prize"])
    lines = ["🏆 <b>Yutuqlar</b>"]
    if prizes:
        for i, pr in enumerate(prizes, 1):
            lines.append(f"{medal(i)} {i}-o'ringa: {html.escape(pr)}")
    else:
        lines.append(f"G'oliblar soni: {c['winners']} ta")
    if c["ends"]:
        rem = max(0, c["ends"] - int(time.time()))
        lines.append(f"🕔 Tugash vaqti: {when(c['ends'])} ({fmt_dhm(rem)})")
    if c["rules"]:
        lines.append(f"\n{html.escape(c['rules'])}")

    text = (
        f"🚀 <b>Like konkursga start berildi</b>\n\n"
        f"<blockquote>" + "\n".join(lines) + "</blockquote>\n\n"
        f"<blockquote>Xammaga omad 🥳</blockquote>\n\n"
        f"👥 Ishtirokchilar: {pcount}"
    )

    def link(label, action, style):
        return b(label, url=f"https://t.me/{BOT_NAME}?start={action}_{cid}", style=style)

    if c["active"]:
        rows = [
            [link("Ishtirok etish", "join", "success")],
            [link("Natijalar", "res", "primary"), link("Ball qo'shish", "ball", "primary")],
            [link("Sozlamalar", "set", "primary"), link("Tugatish", "end", "danger")],
        ]
    else:
        text += "\n\n🏁 <b>Tugadi</b>"
        rows = [[link("Natijalar", "res", "primary")]]
    return text, Markup(inline_keyboard=rows)


def post(cid):
    c = one("SELECT * FROM contests WHERE id=?", cid)
    ps = players(cid)
    ck = c.keys()
    custom_text = c["custom_text"] if "custom_text" in ck else ""
    custom_media = c["custom_media"] if "custom_media" in ck else ""
    if custom_text or custom_media:
        if c["kind"] == "random":
            limit_txt = f"{len(ps)}/{c['max_players']}" if c["max_players"] else str(len(ps))
            counter = f"\n\n👥 Ishtirokchilar: <b>{limit_txt}</b>"
            if c["active"]:
                rows = [[b("✅ Ishtirok etish", url=f"https://t.me/{BOT_NAME}?start=join_{cid}", style="success")]]
            else:
                counter += "\n\n🏁 <b>Tugadi</b>"
                rows = []
        else:
            counter = f"\n\n👥 Ishtirokchilar: <b>{len(ps)}</b>"
            def link(label, action, style):
                return b(label, url=f"https://t.me/{BOT_NAME}?start={action}_{cid}", style=style)
            if c["active"]:
                rows = [
                    [link("Ishtirok etish", "join", "success")],
                    [link("Natijalar", "res", "primary"), link("Ball qo'shish", "ball", "primary")],
                    [link("Sozlamalar", "set", "primary"), link("Tugatish", "end", "danger")],
                ]
            else:
                counter += "\n\n🏁 <b>Tugadi</b>"
                rows = [[link("Natijalar", "res", "primary")]]
        base = custom_text.strip()
        text = (base + counter) if base else counter.lstrip()
        if custom_media and len(text) > 1020:
            text = base[:max(0, 1020 - len(counter))].rstrip() + counter
        return text, Markup(inline_keyboard=rows)
    if c["kind"] in ("nft", "vote"):
        return nft_post(c, len(ps))
    limit_txt = f"{len(ps)}/{c['max_players']}" if c["max_players"] else str(len(ps))
    text = f"<b>{TITLES[c['kind']]} #{cid}</b>\n\nIshtirokchilar: {limit_txt}"
    if c["prize"]:
        text += f"\n🎁 Sovrin: {html.escape(c['prize'])}"
    if c["active"] and c["ends"]:
        rem = max(0, c["ends"] - int(time.time()))
        text += f"\n⏰ Tugaydi: {fmt_dhm(rem)}"
    rows = []
    text += f"\nG'oliblar soni: {c['winners']}"
    if c["active"]:
        rows.append([b("✅ Ishtirok etish", url=f"https://t.me/{BOT_NAME}?start=join_{cid}", style="success")])
    else:
        text += "\n\n🏁 <b>Tugadi</b>"
    return text, Markup(inline_keyboard=rows)


def ref_top_text(limit: int = 10) -> str:
    rows = many(
        "SELECT id, name, username, balance, ref_count "
        "FROM users WHERE ref_count > 0 "
        "ORDER BY ref_count DESC, id ASC LIMIT ?",
        limit
    )
    if not rows:
        return "👥 Hali referal top yo'q."
    lines = [f"🏆 <b>Top {limit} Referallar</b>"]
    for i, r in enumerate(rows, 1):
        uname = f"@{r['username']}" if r["username"] else f"id:{r['id']}"
        lines.append(f"{medal(i)} {html.escape(uname)} — <b>{r['ref_count']}</b> ta ({r['balance']} so'm)")
    return "\n".join(lines)


def fmt_user_short(uid_val, uname, name):
    if uname:
        return f"@{html.escape(uname)}"
    if name:
        return f"{html.escape(name)} (<code>{uid_val}</code>)"
    return f"id:{uid_val}"


def ref_list_view(page: int = 0, per_page: int = 10):
    total_row = one("SELECT COUNT(DISTINCT ref) AS c FROM users WHERE ref IS NOT NULL")
    total = int(total_row["c"]) if total_row else 0
    if total == 0:
        kb = Markup(inline_keyboard=[
            [b("👤 Bitta odam bo'yicha qidirish", "ap:ref_who", style="primary")],
            [b("⬅️ Admin Panel", "apanel_open")],
        ])
        return "🔍 Hali hech kim referal orqali odam chaqirmagan.", kb
    max_page = max(0, (total - 1) // per_page)
    page = max(0, min(page, max_page))
    offset = page * per_page
    rows = many(
        """SELECT u.ref AS inv_id, COUNT(u.id) AS cnt,
                  r.name AS r_name, r.username AS r_username
           FROM users u
           LEFT JOIN users r ON r.id = u.ref
           WHERE u.ref IS NOT NULL
           GROUP BY u.ref
           ORDER BY cnt DESC, u.ref ASC
           LIMIT ? OFFSET ?""",
        per_page, offset
    )
    kb_rows = []
    for r in rows:
        if r["r_username"]:
            label = f"👤 @{r['r_username']} — {r['cnt']} ta"
        elif r["r_name"]:
            label = f"👤 {r['r_name'][:22]} — {r['cnt']} ta"
        else:
            label = f"👤 ID:{r['inv_id']} — {r['cnt']} ta"
        kb_rows.append([b(label, f"ap:ref_inv:{r['inv_id']}:0", style="primary")])
    nav = []
    if page > 0:
        nav.append(b("⬅️ Oldingi", f"ap:ref_list:{page - 1}", style="primary"))
    if page < max_page:
        nav.append(b("Keyingi ➡️", f"ap:ref_list:{page + 1}", style="primary"))
    if nav:
        kb_rows.append(nav)
    kb_rows.append([b("👤 Bitta odam bo'yicha qidirish", "ap:ref_who", style="success")])
    kb_rows.append([b("⬅️ Admin Panel", "apanel_open")])
    text = (
        f"🔍 <b>Kim kimni chaqirdi</b>\n"
        f"Kamida 1 kishi chaqirganlar: <b>{total}</b> ta ({offset + 1}–{offset + len(rows)})\n\n"
        f"Odamni tanlang — kimlarni chaqirgani chiqadi:"
    )
    return text, Markup(inline_keyboard=kb_rows)


def ref_inviter_detail(inv_id: int, page: int = 0, per_page: int = 25):
    inv = one("SELECT id, name, username FROM users WHERE id=?", inv_id)
    who_lbl = fmt_user_short(inv_id, inv["username"] if inv else "", inv["name"] if inv else "")
    total = count("users WHERE ref=?", inv_id)
    if total == 0:
        kb = Markup(inline_keyboard=[
            [b("⬅️ Ro'yxatga qaytish", "ap:ref_list:0", style="primary")],
            [b("⬅️ Admin Panel", "apanel_open")],
        ])
        return f"ℹ️ {who_lbl} hali hech kimni chaqirmagan.", kb
    max_page = max(0, (total - 1) // per_page)
    page = max(0, min(page, max_page))
    offset = page * per_page
    invited = many(
        """SELECT id, name, username, ref_claimed, ref_paid
           FROM users WHERE ref=?
           ORDER BY rowid DESC
           LIMIT ? OFFSET ?""",
        inv_id, per_page, offset
    )
    lines = [f"👥 <b>{who_lbl} chaqirganlari (jami: {total} ta)</b>\n"]
    for i, r in enumerate(invited, offset + 1):
        st = f"✅ +{r['ref_paid']}" if r["ref_claimed"] else "⏳"
        lines.append(f"{i}. {fmt_user_short(r['id'], r['username'], r['name'])} ({st})")
    kb_rows = []
    nav = []
    if page > 0:
        nav.append(b("⬅️ Oldingi", f"ap:ref_inv:{inv_id}:{page - 1}", style="primary"))
    if page < max_page:
        nav.append(b("Keyingi ➡️", f"ap:ref_inv:{inv_id}:{page + 1}", style="primary"))
    if nav:
        kb_rows.append(nav)
    kb_rows.append([b("⬅️ Ro'yxatga qaytish", "ap:ref_list:0", style="primary")])
    kb_rows.append([b("⬅️ Admin Panel", "apanel_open")])
    return "\n".join(lines), Markup(inline_keyboard=kb_rows)


def stars_top_text(limit: int = 10, title: str = "Top 10 Yigilgan Starslar") -> str:
    total_all = one("SELECT COALESCE(SUM(amount), 0) AS s FROM star_donations")["s"]
    rows = many(
        """SELECT d.user_id, SUM(d.amount) AS total, u.username, u.name
           FROM star_donations d
           LEFT JOIN users u ON u.id = d.user_id
           GROUP BY d.user_id
           ORDER BY total DESC, d.user_id ASC
           LIMIT ?""",
        limit
    )
    if not rows:
        return f"⭐ <b>{title}</b>\nJami yig'ilgan: <b>{total_all} Stars</b>\n\nHali stars yuborilmagan."
    lines = [f"⭐ <b>{title}</b>", f"Jami yig'ilgan: <b>{total_all} Stars</b>\n"]
    for i, r in enumerate(rows, 1):
        who = fmt_user_short(r["user_id"], r["username"], r["name"])
        lines.append(f"{medal(i)} {who} — <b>{r['total']} Stars</b>")
    return "\n".join(lines)


def money_top_text(limit: int = 10) -> str:
    total_all = one("SELECT COALESCE(SUM(amount), 0) AS s FROM money_donations")["s"]
    rows = many(
        """SELECT d.user_id, SUM(d.amount) AS total, u.username, u.name
           FROM money_donations d
           LEFT JOIN users u ON u.id = d.user_id
           GROUP BY d.user_id
           ORDER BY total DESC, d.user_id ASC
           LIMIT ?""",
        limit
    )
    if not rows:
        return f"💰 <b>Top {limit} Yigilgan Pullar</b>\nJami yig'ilgan: <b>{total_all} so'm</b>\n\nHali pul yuborilmagan."
    lines = [f"💰 <b>Top {limit} Yigilgan Pullar</b>", f"Jami yig'ilgan: <b>{total_all} so'm</b>\n"]
    for i, r in enumerate(rows, 1):
        who = fmt_user_short(r["user_id"], r["username"], r["name"])
        lines.append(f"{medal(i)} {who} — <b>{r['total']} so'm</b>")
    return "\n".join(lines)


async def top_text(limit: int, cid: int | None = None) -> str:
    if cid:
        c = one("SELECT * FROM contests WHERE id=?", cid)
        if not c:
            return "Konkurs topilmadi."
        ps = players(cid)[:limit]
        prizes = prize_list(c["prize"])
        lines = [f"🏆 <b>Top {limit} — #{cid} ({c['kind'].upper()})</b>"]
        for i, p in enumerate(ps, 1):
            pr = f" — 🎁 {html.escape(prizes[i - 1])}" if i <= len(prizes) else ""
            lines.append(f"{medal(i)} <a href=\"tg://user?id={p['user']}\">{html.escape(p['name'])}</a> — <b>{p['score']}</b> ball{pr}")
        return "\n".join(lines) if ps else "Ishtirokchi yo'q."
    rows = many("""
        SELECT p.user, p.name, p.contest,
               (p.bonus + MIN(p.reactions, ?) * ? + p.stars * ? + MIN(p.comments, ?) * ?
                + (SELECT COUNT(*) FROM votes v WHERE v.player=p.id)) AS score
        FROM players p ORDER BY score DESC, p.id LIMIT ?
    """, MAX_REACTIONS, REACTION_PTS, STAR_PTS, MAX_COMMENTS, COMMENT_PTS, limit)
    lines = [f"🏆 <b>Umumiy Top {limit}</b>"]
    for i, r in enumerate(rows, 1):
        lines.append(f"{medal(i)} <a href=\"tg://user?id={r['user']}\">{html.escape(r['name'])}</a> — <b>{r['score']}</b> ball (#{r['contest']})")
    return "\n".join(lines) if rows else "Hali natija yo'q."


async def results(m, c):
    await m.answer(await top_text(20, c["id"]), disable_web_page_preview=True)


async def panel(m, bot, chat):
    ch = one("SELECT * FROM channels WHERE id=?", chat)
    rows = [[b(f"{'✅' if ch['need_sub'] else '❌'} O'z kanaliga obuna shart", f"sub:{chat}")]]
    for r in many("SELECT * FROM sponsors WHERE chat=?", chat):
        rows.append([b(f"🗑 {r['username']} ni olib tashlash", f"del:{chat}:{r['sponsor']}", style="danger")])
    rows.append([b("➕ Majburiy kanal qo'shish", f"add:{chat}", style="success")])
    await m.answer(f"⚙️ <b>Admin panel: {html.escape(ch['title'])}</b>", reply_markup=Markup(inline_keyboard=rows))


async def render_gates_panel(send):
    rows = [[b(f"{'✅' if g['active'] else '❌'} {g['title']}", f"ap:gtoggle:{g['chat_id']}"),
             b("🗑", f"ap:gdel:{g['chat_id']}")] for g in many("SELECT * FROM bot_gates")]
    rows.append([b("➕ Kanal qo'shish", "ap:gadd", style="success")])
    rows.append([b("⬅️ Admin Panel", "apanel_open")])
    await send("🚪 <b>Botga kirish kanallari:</b>", reply_markup=Markup(inline_keyboard=rows))


async def deep_link(m, action, cid):
    c = one("SELECT * FROM contests WHERE id=?", cid)
    if not c:
        return await m.answer("Topilmadi.")
    if action == "res":
        return await results(m, c)
    if not await is_admin(m.bot, c["chat"], m.from_user.id):
        return await m.answer("⛔ Bu tugma faqat kanal adminlari uchun.")
    if action == "set":
        return await panel(m, m.bot, c["chat"])
    if not c["active"]:
        return await m.answer("Battle tugagan.")
    if action == "end":
        return await m.answer(f"#{cid} battle tugatilsinmi?", reply_markup=Markup(
            inline_keyboard=[[b("Ha, tugatish", f"end:{cid}", style="danger")]]))
    states[m.from_user.id] = ("ball", {"cid": cid, "mode": "add"})
    await results(m, c)
    await m.answer("Yozing: o'rin tur soni (masalan: 1 s 2 yoki 1 10)")


async def refresh(bot, cid):
    c = one("SELECT * FROM contests WHERE id=?", cid)
    if not c:
        return
    text, kb = post(cid)
    mtype = c["custom_media_type"] if "custom_media_type" in c.keys() else ""
    try:
        if mtype:
            await bot.edit_message_caption(chat_id=c["chat"], message_id=c["msg"], caption=text, reply_markup=kb)
        else:
            await bot.edit_message_text(text, chat_id=c["chat"], message_id=c["msg"], reply_markup=kb,
                                        disable_web_page_preview=True)
    except TelegramRetryAfter as e:
        await asyncio.sleep(e.retry_after)
        await refresh(bot, cid)
    except Exception:
        pass


async def refresh_player_card(bot, pid):
    p = one("SELECT * FROM players WHERE id=?", pid)
    if not p or not p["post_msg"]:
        return
    c = one("SELECT * FROM contests WHERE id=?", p["contest"])
    if not c:
        return
    try:
        await bot.edit_message_text(participant_card_text(p), chat_id=c["chat"], message_id=p["post_msg"],
                                    reply_markup=participant_kb(p))
    except TelegramRetryAfter as e:
        await asyncio.sleep(e.retry_after)
        await refresh_player_card(bot, pid)
    except Exception:
        pass


async def later(bot, cid):
    if cid in pending:
        return
    pending.add(cid)
    await asyncio.sleep(1.2)
    pending.discard(cid)
    await refresh(bot, cid)


async def later_player(bot, pid):
    if pid in pending_players:
        return
    pending_players.add(pid)
    await asyncio.sleep(0.8)
    pending_players.discard(pid)
    await refresh_player_card(bot, pid)


async def create(bot, kind, chat, owner, winners=1, prize="", secs=0, rules="", max_players=0,
                 custom_text="", custom_media="", custom_media_type=""):
    ends = int(time.time() + secs) if secs else 0
    cid = q(
        "INSERT INTO contests(kind,chat,owner,winners,prize,ends,rules,started,max_players,custom_text,custom_media,custom_media_type) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        kind, chat, owner, winners, prize, ends, rules, int(time.time()), max_players,
        custom_text, custom_media, custom_media_type
    ).lastrowid
    text, kb = post(cid)
    try:
        if custom_media_type == "photo":
            msg = await bot.send_photo(chat, custom_media, caption=text, reply_markup=kb)
        elif custom_media_type == "video":
            msg = await bot.send_video(chat, custom_media, caption=text, reply_markup=kb)
        elif custom_media_type == "animation":
            msg = await bot.send_animation(chat, custom_media, caption=text, reply_markup=kb)
        else:
            msg = await bot.send_message(chat, text, reply_markup=kb, disable_web_page_preview=True)
    except Exception:
        q("DELETE FROM contests WHERE id=?", cid)
        raise
    q("UPDATE contests SET msg=? WHERE id=?", msg.message_id, cid)
    return cid


async def finish(bot, cid):
    c = one("SELECT * FROM contests WHERE id=?", cid)
    if not q("UPDATE contests SET active=0 WHERE id=? AND active=1", cid).rowcount:
        return
    ps = players(cid)
    prizes = prize_list(c["prize"])
    if not ps or (c["kind"] != "random" and ps[0]["score"] <= 0):
        result = "G'olib aniqlanmadi."
    else:
        win = random.SystemRandom().sample(ps, min(c["winners"], len(ps))) if c["kind"] == "random" else ps[:max(c["winners"], len(prizes), 1)]
        lines = []
        for i, p in enumerate(win, 1):
            pr = f" — 🎁 {html.escape(prizes[i - 1])}" if i <= len(prizes) else ""
            lines.append(f"{medal(i)} <a href=\"tg://user?id={p['user']}\">{html.escape(p['name'])}</a> ({p['score']} ball){pr}")
        result = "🏆 <b>G'oliblar:</b>\n" + "\n".join(lines)
    await refresh(bot, cid)
    if c["kind"] == "vote":
        for p in ps:
            await refresh_player_card(bot, p["id"])
    await bot.send_message(c["chat"], f"<b>{TITLES[c['kind']]} #{cid} yakunlandi!</b>\n\n{result}")


async def comment_warning(bot, chat_id):
    try:
        linked = (await bot.get_chat(chat_id)).linked_chat_id
        if not linked:
            return "⚠️ Kanalga muhokama guruhi ulanmagan, kommentlar hisoblanmaydi."
        me = await bot.me()
        if (await bot.get_chat_member(linked, me.id)).status == "administrator":
            return ""
    except Exception as e:
        print("Muhokama guruhini tekshirib bo'lmadi:", e)
    return "⚠️ Bot muhokama guruhida admin emas, kommentlar hisoblanmaydi."


def requested(chat, uid) -> bool:
    return bool(one("SELECT 1 FROM join_requests WHERE chat=? AND user=?", chat, uid))


def invite_link(text):
    m = re.fullmatch(r"(?:https?://)?t\.me/((?:\+|joinchat/)[\w-]+)", text.strip())
    return f"https://t.me/{m.group(1)}" if m else None


async def private_channel(m):
    """Forward qilingan postdan yopiq kanalni oladi; bot admin bo'lmasa None."""
    ch = getattr(m.forward_origin, "chat", None)
    if not ch or ch.type != "channel" or not await is_admin(m.bot, ch.id, (await m.bot.me()).id):
        return None
    return ch


ASK_FORWARD = ("Endi o'sha yopiq kanaldan bitta postni shu yerga forward qiling.\n"
               "Bot kanalda admin bo'lishi va taklif qilish (invite users) huquqiga ega bo'lishi shart.")


@dp.chat_join_request()
async def on_join_request(req: ChatJoinRequest):
    q("INSERT OR IGNORE INTO join_requests VALUES(?,?)", req.chat.id, req.from_user.id)
    if one("SELECT 1 FROM bot_gates WHERE chat_id=? AND active=1", req.chat.id):
        await claim_referral_if_ready(req.bot, req.from_user.id)


async def check_bot_gates(bot, uid: int):
    if get_rank(uid) != "none":
        return []
    return await missing_gates(bot, uid)


async def missing_gates(bot, uid: int, strict: bool = False):
    missing = []
    for g in many("SELECT * FROM bot_gates WHERE active=1"):
        try:
            m = await bot.get_chat_member(g["chat_id"], uid)
            if m.status in ("left", "kicked") or (m.status == "restricted" and not m.is_member):
                if strict or not requested(g["chat_id"], uid):
                    missing.append(g)
        except Exception as e:
            print(f"Obunani tekshirib bo'lmadi ({g['username']}): {e}")
            missing.append(dict(g, error=True))
    return missing


def gates_markup(missing):
    rows = []
    for g in missing:
        uname = (g["username"] or "").lstrip("@")
        if uname:
            url = uname if uname.startswith("https://") else f"https://t.me/{uname}"
            rows.append([b(f"➕ {g['title'] or uname}", url=url)])
    rows.append([b("✅ Tasdiqlash", "check_gates", style="success")])
    return Markup(inline_keyboard=rows)


def stats_text():
    now = int(time.time())
    return (f"👥 Userlar: {count('users')}\n"
            f"🟢 24 soatda faol: {count('users WHERE last_seen>=?', now - 86400)}\n"
            f"📅 7 kunda faol: {count('users WHERE last_seen>=?', now - 7 * 86400)}")


def register_user(user, ref_id=None):
    uid = user.id
    uname = (user.username or "").lower()
    existing = one("SELECT * FROM users WHERE id=?", uid)

    # Yangi foydalanuvchi ham, avval botni ishlatgan foydalanuvchi ham
    # birinchi yaroqli referral havolasi orqali taklif qilinishi mumkin.
    valid_ref = (
        int(ref_id)
        if ref_id and int(ref_id) != uid
        and one("SELECT 1 FROM users WHERE id=?", int(ref_id))
        else None
    )

    if not existing:
        q("INSERT INTO users(id,name,username,ref,ref_claimed,balance,ref_count) VALUES(?,?,?,?,0,0,0)",
          uid, user.full_name[:30], uname, valid_ref)
    elif valid_ref and not existing["ref"] and not existing["ref_claimed"]:
        # Oldindan ro'yxatdan o'tgan, lekin hali hech kimga biriktirilmagan user.
        # Referrer mavjud bo'lsa, birinchi referral manbasini saqlab qolamiz.
        q("UPDATE users SET name=?, username=?, ref=? WHERE id=? AND ref IS NULL AND ref_claimed=0",
          user.full_name[:30], uname, valid_ref, uid)
    else:
        q("UPDATE users SET name=?, username=? WHERE id=?", user.full_name[:30], uname, uid)

    q("UPDATE users SET last_seen=? WHERE id=?", int(time.time()), uid)


async def claim_referral_if_ready(bot, uid: int):
    u = one("SELECT ref, ref_claimed, username, name FROM users WHERE id=?", uid)
    if not u or not u["ref"] or u["ref_claimed"]:
        return

    # Zayavka (join request) yuborganlar ham o'tadi (strict=False);
    # xato bergan (bot admin bo'lmagan) kanallar referalni to'xtatib qo'ymaydi.
    missing = await missing_gates(bot, uid, strict=False)
    real_missing = [g for g in missing if not (isinstance(g, dict) and g.get("error"))]
    if real_missing:
        print(f"Referal kutilmoqda (uid={uid}, missing={[g['chat_id'] for g in real_missing]})")
        return

    ref_id = int(u["ref"])
    # Bir user uchun bonus faqat bir marta beriladi (takroriy callback/startdan himoya).
    upd = q(
        "UPDATE users SET ref_claimed=1, ref_paid=? "
        "WHERE id=? AND ref_claimed=0 AND ref IS NOT NULL",
        REF_BONUS, uid
    )
    if upd.rowcount:
        q("UPDATE users SET balance=balance+?, ref_count=ref_count+1 WHERE id=?",
          REF_BONUS, ref_id)
        try:
            who = f"@{u['username']}" if u["username"] else html.escape(u["name"])
            await bot.send_message(
                ref_id,
                f"🎉 Yangi tasdiqlangan referal ({who})! "
                f"Balansingizga +{REF_BONUS} so'm qo'shildi."
            )
        except Exception as e:
            print("Referal xabari yuborilmadi:", e)


async def revoke_referral(bot, uid: int):
    u = one("SELECT ref, ref_claimed, ref_paid, username, name FROM users WHERE id=?", uid)
    if not u or not u["ref"] or not u["ref_claimed"]:
        return
    if not q("UPDATE users SET ref_claimed=0 WHERE id=? AND ref_claimed=1", uid).rowcount:
        return
    # pul sarflab bo'lingan bo'lsa balans minusga tushadi
    q("UPDATE users SET balance=balance-?, ref_count=MAX(0, ref_count-1) WHERE id=?", u["ref_paid"], u["ref"])
    try:
        who = f"@{u['username']}" if u["username"] else html.escape(u["name"])
        await bot.send_message(u["ref"], f"⚠️ Referalingiz ({who}) kanaldan chiqib ketdi. Balansingizdan -{u['ref_paid']} so'm qaytarib olindi.")
    except Exception:
        pass


async def gate_middleware(handler, event, data):
    """Shaxsiy chatda har bir xabar va tugmada majburiy obunani tekshiradi."""
    msg = event.message if isinstance(event, CallbackQuery) else event
    uid = event.from_user.id
    if msg is None or msg.chat.type != "private":
        return await handler(event, data)
    if isinstance(event, CallbackQuery):
        cd = event.data or ""
        free = cd == "check_gates" or cd.startswith(("lang:", "vote:", "cap:", "ap:", "apanel", "ord_ok:", "ord_no:"))
    else:
        first = ((event.text or "").split() or [""])[0].split("@")[0]
        free = first in ("/start", "/ap") or states.get(uid, ("",))[0] == "auth_pass"
    if not free:
        missing = await check_bot_gates(data["bot"], uid)
        if missing:
            if isinstance(event, CallbackQuery):
                await event.answer()
            return await msg.answer("Botdan foydalanish uchun quyidagi kanallarga obuna bo'ling va tasdiqlang:",
                                    reply_markup=gates_markup(missing))
    return await handler(event, data)


dp.message.middleware(gate_middleware)
dp.callback_query.middleware(gate_middleware)


@dp.message(CommandStart(), F.chat.type == "private")
async def start(m: Message, command: CommandObject):
    uid = m.from_user.id
    if is_banned(uid):
        return await m.answer("⛔ Siz botdan bloklangansiz.")
    states.pop(uid, None)
    arg = command.args or ""
    ref = int(arg[4:]) if arg.startswith("ref_") and arg[4:].isdigit() and len(arg) < 20 else None
    register_user(m.from_user, ref)

    if not one("SELECT lang FROM users WHERE id=?", uid)["lang"]:
        states[uid] = ("pending_start", arg)
        return await m.answer(PICK_LANG, reply_markup=lang_kb())
    await proceed(m, arg)


async def proceed(m, arg):
    uid = m.from_user.id
    states.pop(uid, None)
    missing = await check_bot_gates(m.bot, uid)
    if missing:
        states[uid] = ("pending_start", arg)
        return await m.answer("Botdan foydalanish uchun quyidagi kanallarga obuna bo'ling va tasdiqlang:",
                              reply_markup=gates_markup(missing))

    await claim_referral_if_ready(m.bot, uid)

    if arg == "cap":
        return await captcha(m)
    action, _, num = arg.partition("_")
    if action in ("res", "end", "set", "ball") and num.isdigit():
        return await deep_link(m, action, int(num))
    if arg.startswith("join_") and arg[5:].isdigit():
        return await join(m, int(arg[5:]))
    await m.answer(WELCOME, reply_markup=menu(uid))


@dp.message(Command("ap"), F.chat.type == "private")
async def ap_cmd(m: Message):
    uid = m.from_user.id
    if is_banned(uid):
        return
    states[uid] = ("auth_pass", None)
    await m.answer("🔐 Admin panel parolini kiriting:")


@dp.message(Command("top5", "top10"), F.chat.type == "private")
async def top_cmd(m: Message, command: CommandObject):
    limit = 5 if command.command.lower() == "top5" else 10
    cid = int(command.args) if (command.args or "").isdigit() else None
    await m.answer(await top_text(limit, cid), disable_web_page_preview=True)


async def is_admin(bot, chat, user):
    try:
        m = await bot.get_chat_member(chat, user)
        return m.status in ("creator", "administrator")
    except Exception:
        return False


async def subscribed(bot, chat, user):
    ch = one("SELECT need_sub FROM channels WHERE id=?", chat)
    need = [chat] if not ch or ch["need_sub"] else []
    need += [r["sponsor"] for r in many("SELECT sponsor FROM sponsors WHERE chat=?", chat)]
    for target in need:
        try:
            if (await bot.get_chat_member(target, user)).status in ("left", "kicked") and not requested(target, user):
                return False
        except Exception:
            return False
    return True


def sponsor_text(chat):
    names = [r["username"] for r in many("SELECT username FROM sponsors WHERE chat=?", chat)]
    return " " + " ".join(names) if names else ""


async def join(m: Message, cid):
    c = one("SELECT * FROM contests WHERE id=? AND active=1", cid)
    if not c:
        return await m.answer("Bu konkurs tugagan yoki topilmadi.")
    if not await subscribed(m.bot, c["chat"], m.from_user.id):
        return await m.answer("Avval kanal va homiylarga obuna bo'ling." + sponsor_text(c["chat"]))
    if one("SELECT 1 FROM players WHERE contest=? AND user=?", cid, m.from_user.id):
        return await m.answer("Siz bu konkursda allaqachon qatnashyapsiz ✅")
    cur_players = players(cid)
    if c["kind"] == "random" and c["max_players"] and len(cur_players) >= c["max_players"]:
        await finish(m.bot, cid)
        return await m.answer("Ishtirokchilar limiti to'ldi, konkurs yakunlandi.")

    uname = m.from_user.username or ""
    attempt = count("players WHERE user=?", m.from_user.id) + 1
    pid = q(
        "INSERT INTO players(contest,user,name,username,attempt) VALUES(?,?,?,?,?)",
        cid, m.from_user.id, m.from_user.full_name[:30], uname, attempt
    ).lastrowid
    p = one("SELECT * FROM players WHERE id=?", pid)

    if c["kind"] in ("nft", "vote"):
        try:
            try:
                pmsg = await m.bot.send_message(
                    c["chat"], participant_card_text(p),
                    reply_markup=participant_kb(p),
                    reply_to_message_id=c["msg"] if c["msg"] else None
                )
            except Exception:
                pmsg = await m.bot.send_message(c["chat"], participant_card_text(p), reply_markup=participant_kb(p))
            q("UPDATE players SET post_msg=? WHERE id=?", pmsg.message_id, pid)
        except Exception as e:
            print("Ishtirokchi posti chiqmadi:", e)

    await refresh(m.bot, cid)
    await m.answer("✅ Tabriklaymiz, siz konkursga qo'shildingiz!")
    if c["kind"] == "random" and c["max_players"] and len(players(cid)) >= c["max_players"]:
        await finish(m.bot, cid)


# ---------------- MENYU ( / buyruqlari ) ----------------
MENU_CMDS = {"profil": "link", "ref": "ref_menu", "reftop": "ref_top", "dokon": "shop",
             "promo": "promo_use", "til": "lang_menu", "yordam": "help", "stat": "stats"}
CMD_ORDER = ["start", "top5", "top10", "profil", "ref", "reftop", "dokon", "promo", "til", "yordam", "stat", "cancel"]
CMD_TEXT = {
    "uz": ["Botni ishga tushirish", "Top 5", "Top 10", "Profil va balans", "Referal havolam",
           "Referal top", "Do'kon", "Promocode kiritish", "Tilni o'zgartirish", "Yordam", "Statistika", "Bekor qilish"],
    "ru": ["Запустить бота", "Топ 5", "Топ 10", "Профиль и баланс", "Моя реферальная ссылка",
           "Топ рефералов", "Магазин", "Ввести промокод", "Сменить язык", "Помощь", "Статистика", "Отмена"],
    "en": ["Start the bot", "Top 5", "Top 10", "Profile and balance", "My referral link",
           "Top referrers", "Shop", "Enter a promo code", "Change language", "Help", "Statistics", "Cancel"],
}


def commands(lang):
    texts = CMD_TEXT.get(lang) or CMD_TEXT["uz"]
    if lang == "cyr":
        texts = [cyrillic(x) for x in texts]
    return [BotCommand(command=c, description=d) for c, d in zip(CMD_ORDER, texts)]


@dp.message(Command(*MENU_CMDS), F.chat.type == "private")
async def menu_command(m: Message, command: CommandObject):
    async def noop(*a, **k):
        pass
    await buttons(SimpleNamespace(from_user=m.from_user, data=MENU_CMDS[command.command.lower()],
                                  bot=m.bot, message=m, answer=noop))


@dp.message(Command("bekor", "cancel"), F.chat.type == "private")
async def cancel(m: Message):
    states.pop(m.from_user.id, None)
    await m.answer("Bekor qilindi.", reply_markup=menu(m.from_user.id))


async def captcha(m):
    x, y = random.randint(2, 9), random.randint(2, 9)
    states[m.from_user.id] = ("captcha", x + y)
    options = [x + y, *random.sample([n for n in range(4, 19) if n != x + y], 3)]
    random.shuffle(options)
    await m.answer(f"🤖 Robot emasligingizni tasdiqlang: {x} + {y} = ?",
                   reply_markup=Markup(inline_keyboard=[[b(str(n), f"cap:{n}") for n in options]]))


@dp.callback_query(F.data.startswith("cap:"))
async def check_captcha(cq: CallbackQuery):
    step, answer = states.pop(cq.from_user.id, (None, None))
    await cq.answer()
    if step == "captcha" and int(cq.data[4:]) == answer:
        q("INSERT OR IGNORE INTO verified VALUES(?)", cq.from_user.id)
        return await cq.message.edit_text("✅ Tasdiqlandi. Kanalga qaytib, ovoz bering.")
    await cq.message.delete()
    await captcha(cq.message.model_copy(update={"from_user": cq.from_user}).as_(cq.bot))


@dp.message_reaction()
async def on_reaction(event: MessageReactionUpdated):
    p = one("SELECT p.id, p.contest, p.reactions, p.stars FROM players p JOIN contests c ON c.id=p.contest "
            "WHERE c.chat=? AND p.post_msg=? AND c.active=1", event.chat.id, event.message_id)
    if not p:
        return

    def count_kinds(reactions):
        reg, paid = 0, 0
        for r in (reactions or []):
            if getattr(r, "type", None) == "paid":
                paid += 1
            else:
                reg += 1
        return reg, paid

    old_reg, old_paid = count_kinds(event.old_reaction)
    new_reg, new_paid = count_kinds(event.new_reaction)
    diff_reg = new_reg - old_reg
    diff_paid = new_paid - old_paid

    changed = False
    if diff_reg != 0:
        new_val = max(0, min(MAX_REACTIONS, p["reactions"] + diff_reg))
        if new_val != p["reactions"]:
            q("UPDATE players SET reactions=? WHERE id=?", new_val, p["id"])
            changed = True
    if diff_paid != 0:
        new_stars = max(0, p["stars"] + diff_paid)
        if new_stars != p["stars"]:
            q("UPDATE players SET stars=? WHERE id=?", new_stars, p["id"])
            changed = True

    if changed:
        await later_player(event.bot, p["id"])
        await later(event.bot, p["contest"])


@dp.message_reaction_count()
async def on_reaction_count(event: MessageReactionCountUpdated):
    p = one("SELECT p.id, p.contest, p.reactions, p.stars, p.tg_stars FROM players p JOIN contests c ON c.id=p.contest "
            "WHERE c.chat=? AND p.post_msg=? AND c.active=1", event.chat.id, event.message_id)
    if not p:
        return
    key = (event.chat.id, event.message_id)
    if key in last_count and event.date < last_count[key]:
        return
    last_count[key] = event.date
    reg, paid = 0, 0
    for item in (event.reactions or []):
        rtype = getattr(getattr(item, "type", None), "type", None)
        cnt = int(getattr(item, "total_count", 0) or 0)
        if rtype == "paid":
            paid += cnt
        else:
            reg += cnt
    reg_capped = min(MAX_REACTIONS, reg)
    changed = False
    if reg_capped != p["reactions"]:
        q("UPDATE players SET reactions=? WHERE id=?", reg_capped, p["id"])
        changed = True
    if paid != p["tg_stars"]:
        q("UPDATE players SET stars=MAX(0, stars+?), tg_stars=? WHERE id=?", paid - p["tg_stars"], paid, p["id"])
        changed = True
    if changed:
        await later_player(event.bot, p["id"])
        await later(event.bot, p["contest"])


@dp.my_chat_member()
async def on_my_chat_member(event):
    status = event.new_chat_member.status
    if status in ("left", "kicked"):
        q("DELETE FROM known_chats WHERE id=?", event.chat.id)
    else:
        record_chat(event.chat)


@dp.message(F.chat.type.in_({"group", "supergroup"}), F.is_automatic_forward)
async def on_channel_post_copy(m: Message):
    record_chat(m.chat)
    origin = m.forward_origin
    if getattr(origin, "type", None) == "channel":
        record_chat(origin.chat)
        q("INSERT OR REPLACE INTO threads VALUES(?,?,?,?)", m.chat.id, m.message_id, origin.chat.id, origin.message_id)


@dp.message(F.chat.type.in_({"group", "supergroup"}))
async def on_comment(m: Message):
    record_chat(m.chat)
    if not m.from_user:
        return
    rep = m.reply_to_message
    origin = rep.forward_origin if rep and rep.is_automatic_forward else None
    if getattr(origin, "type", None) == "channel":
        chat_id, msg_id = origin.chat.id, origin.message_id
    else:  # komment ichidagi javoblar
        root = m.message_thread_id or (rep.message_id if rep else None)
        t = one("SELECT channel, post FROM threads WHERE chat=? AND msg=?", m.chat.id, root)
        if not t:
            print(f"Komment sanalmadi: xabar kanal postiga bog'lanmagan (guruh {m.chat.id})")
            return
        chat_id, msg_id = t["channel"], t["post"]
    p = one("SELECT p.id, p.contest, p.comments FROM players p JOIN contests c ON c.id=p.contest "
            "WHERE c.chat=? AND p.post_msg=? AND c.active=1", chat_id, msg_id)
    if not p:
        print(f"Komment sanalmadi: {msg_id}-post faol battle ishtirokchisining posti emas")
        return
    if p["comments"] >= MAX_COMMENTS:
        return
    try:
        q("INSERT INTO comment_votes(contest,voter,player) VALUES(?,?,?)", p["contest"], m.from_user.id, p["id"])
    except sqlite3.IntegrityError:
        print(f"Komment sanalmadi: {m.from_user.id} bu battle'da allaqachon komment bergan")
        return
    print(f"Komment sanaldi: +{COMMENT_PTS} ball")
    q("UPDATE players SET comments=MIN(?, comments+1) WHERE id=?", MAX_COMMENTS, p["id"])
    await later_player(m.bot, p["id"])
    await later(m.bot, p["contest"])


@dp.pre_checkout_query()
async def on_pre_checkout(pre: PreCheckoutQuery):
    await pre.answer(ok=True)


@dp.message(F.successful_payment)
async def on_successful_payment(m: Message):
    sp = m.successful_payment
    if not sp or not (sp.invoice_payload or "").startswith("dstar:"):
        return
    uid = m.from_user.id
    amount = int(sp.total_amount)
    q("INSERT INTO star_donations(user_id, amount, created) VALUES(?,?,?)", uid, amount, int(time.time()))
    await m.answer(f"✅ Rahmat! <b>{amount} Stars</b> muvaffaqiyatli qabul qilindi!", reply_markup=menu(uid))
    target = one("SELECT id FROM users WHERE LOWER(username)='vmzhs'")
    if target:
        uname = await fetch_username(m.bot, uid)
        sender_lbl = f"@{uname}" if uname else html.escape(m.from_user.full_name[:30])
        total_all = one("SELECT COALESCE(SUM(amount), 0) AS s FROM star_donations")["s"]
        try:
            await m.bot.send_message(
                target["id"],
                f"⭐ <b>Yangi Stars yordam!</b>\n\n"
                f"👤 Kimdan: {sender_lbl} (TG-ID: <code>{uid}</code>)\n"
                f"⭐ Miqdor: <b>{amount} Stars</b>\n"
                f"📊 Jami yig'ilgan: <b>{total_all} Stars</b>"
            )
        except Exception as e:
            print("Vmzhs ga stars xabari yuborilmadi:", e)


async def admin_contest(m, args):
    if not args or not args[0].isdigit():
        await m.answer("Masalan: /top 5")
        return None
    c = one("SELECT * FROM contests WHERE id=?", int(args[0]))
    if not c or not await is_admin(m.bot, c["chat"], m.from_user.id):
        await m.answer("Topilmadi yoki siz admin emassiz.")
        return None
    return c


@dp.message(Command("top", "export", "ochir", "qayta"), F.chat.type == "private")
async def manage(m: Message, command: CommandObject):
    args = (command.args or "").split()
    c = await admin_contest(m, args)
    if not c:
        return
    ps = players(c["id"])
    cmd = command.command.lower()
    if cmd == "top":
        return await m.answer(await top_text(20, c["id"]))
    if cmd == "export":
        rows = ["orin;ism;telegram_id;reaksiya;stars;komment;jami_ball"]
        for i, p in enumerate(ps, 1):
            rows.append(f"{i};{p['name']};{p['user']};{min(p['reactions'], MAX_REACTIONS)};{p['stars']};{min(p['comments'], MAX_COMMENTS)};{p['score']}")
        return await m.answer_document(BufferedInputFile("\n".join(rows).encode("utf-8-sig"), f"konkurs_{c['id']}.csv"))
    if cmd == "ochir":
        if len(args) != 2 or not args[1].isdigit() or not 1 <= int(args[1]) <= len(ps) or not c["active"]:
            return await m.answer("Format: /ochir raqam o'rin")
        pid = ps[int(args[1]) - 1]["id"]
        q("DELETE FROM votes WHERE player=?", pid)
        q("DELETE FROM comment_votes WHERE player=?", pid)
        q("DELETE FROM players WHERE id=?", pid)
        await refresh(m.bot, c["id"])
        return await m.answer("O'chirildi.")
    if c["active"] or c["kind"] != "random" or not ps:
        return await m.answer("/qayta faqat tugagan random konkurs uchun.")
    win = random.SystemRandom().sample(ps, min(c["winners"], len(ps)))
    names = "\n".join(f'<a href="tg://user?id={p["user"]}">{html.escape(p["name"])}</a>' for p in win)
    await m.bot.send_message(c["chat"], f"🔁 <b>#{c['id']} qayta o'ynaldi:</b>\n{names}")


@dp.message(Command("homiy"), F.chat.type == "private")
async def sponsor(m: Message, command: CommandObject):
    args = (command.args or "").split()
    if len(args) != 2 or not all(a.startswith("@") for a in args):
        return await m.answer("Format: /homiy @kanalim @homiy")
    try:
        main_ch, other = await m.bot.get_chat(args[0]), await m.bot.get_chat(args[1])
    except Exception:
        return await m.answer("Kanal topilmadi.")
    if not await is_admin(m.bot, main_ch.id, m.from_user.id):
        return await m.answer("Siz admin emassiz.")
    if q("DELETE FROM sponsors WHERE chat=? AND sponsor=?", main_ch.id, other.id).rowcount:
        return await m.answer("Homiy o'chirildi.")
    me = await m.bot.me()
    if not await is_admin(m.bot, other.id, me.id):
        return await m.answer("Botni homiy kanalga ham admin qiling.")
    q("INSERT INTO sponsors VALUES(?,?,?)", main_ch.id, other.id, args[1])
    await m.answer("Homiy qo'shildi ✅")


@dp.message(Command("tugat"), F.chat.type == "private")
async def end_cmd(m: Message, command: CommandObject):
    if not (command.args or "").isdigit():
        return await m.answer("Masalan: /tugat 5")
    c = one("SELECT * FROM contests WHERE id=? AND active=1", int(command.args))
    if not c or not await is_admin(m.bot, c["chat"], m.from_user.id):
        return await m.answer("Topilmadi.")
    await finish(m.bot, c["id"])
    await m.answer("Yakunlandi 🏁")


async def ask_next(m, uid, kind, chat):
    data = {"kind": kind, "chat": chat, "max_players": 0}
    if kind in ("random", "nft"):
        states[uid] = ("winners", data)
        return await m.answer("Nechta o'rin (g'olib) bo'lsin? (Masalan: 5)")
    states[uid] = ("prize", data)
    await m.answer("Sovrin nima? (yo'q bo'lsa - yozing)")


def resolve_user(target: str):
    t = target.strip()
    if t.isdigit():
        return one("SELECT * FROM users WHERE id=?", int(t))
    uname = t.lstrip("@").lower()
    return one("SELECT * FROM users WHERE LOWER(username)=?", uname)


@dp.message(F.chat.type == "private", F.text | F.forward_origin | F.photo | F.video | F.animation)
async def text_input(m: Message):
    uid = m.from_user.id
    if is_banned(uid):
        return await m.answer("⛔ Siz bloklangansiz.")
    register_user(m.from_user)
    t = (m.text or "").strip()

    if uid in states and states[uid][0] == "auth_pass":
        states.pop(uid, None)
        if t == ADMIN_PASS:
            rank = get_rank(uid)
            if rank == "none":
                q("INSERT OR IGNORE INTO bot_admins(user_id,rank,added_by) VALUES(?,?,?)", uid, "kotta", uid)
                rank = "kotta"
            authed_ap.add(uid)
            return await m.answer(f"✅ Admin panel ochildi (rank: <b>{rank}</b>).", reply_markup=apanel_kb(rank))
        return await m.answer("❌ Parol noto'g'ri.", reply_markup=menu(uid))

    if uid not in states:
        return
    step, data = states[uid]

    if step == "pending_start":
        return await proceed(m, data)

    if step == "donate_amount":
        if not t.isdigit() or int(t) < 1:
            return await m.answer("Iltimos, musbat son kiriting (masalan: 1000). Bekor qilish: /cancel")
        amount = int(t)
        u = one("SELECT balance FROM users WHERE id=?", uid)
        bal = u["balance"] if u else 0
        if amount > bal:
            return await m.answer(f"❌ Balansingizda yetarli pul yo'q (Balans: <b>{bal} so'm</b>). Boshqa summa yozing yoki /cancel:")
        states.pop(uid, None)
        kb = Markup(inline_keyboard=[[
            b("✅ Ha, aniq", f"donate_confirm:{amount}", style="success"),
            b("❌ Yo'q", "donate_no", style="danger"),
        ]])
        return await m.answer(f"Aniq <b>{amount} so'm</b> ni bot uchun berasizmi?", reply_markup=kb)

    if step == "donate_stars_amt":
        if not t.isdigit() or not 1 <= int(t) <= 10000:
            return await m.answer("1 dan 10000 gacha son kiriting (masalan: 15, 50, 100). Bekor qilish: /cancel")
        amount = int(t)
        states.pop(uid, None)
        kb = Markup(inline_keyboard=[[
            b("✅ Ha, aniq", f"dstar_pay:{amount}", style="success"),
            b("❌ Yo'q", "dstar_no", style="danger"),
        ]])
        return await m.answer(f"Aniq <b>{amount} Stars</b> ni prosta tak berasizmi?", reply_markup=kb)

    if step == "ap_ref_who" and has_rank(uid, "kichik"):
        states.pop(uid, None)
        target = resolve_user(t)
        if not target:
            return await m.answer("❌ Foydalanuvchi topilmadi.", reply_markup=apanel_kb(get_rank(uid)))
        invited = many("SELECT id, name, username, ref_claimed, ref_paid FROM users WHERE ref=? ORDER BY rowid DESC LIMIT 50", target["id"])
        who_lbl = fmt_user_short(target["id"], target["username"], target["name"])
        if not invited:
            return await m.answer(f"ℹ️ {who_lbl} hali hech kimni taklif qilmagan.", reply_markup=apanel_kb(get_rank(uid)))
        lines = [f"👥 <b>{who_lbl} chaqirganlar ({len(invited)} ta):</b>\n"]
        for i, r in enumerate(invited, 1):
            st = f"✅ +{r['ref_paid']}" if r["ref_claimed"] else "⏳"
            lines.append(f"{i}. {fmt_user_short(r['id'], r['username'], r['name'])} ({st})")
        return await m.answer("\n".join(lines), reply_markup=apanel_kb(get_rank(uid)))

    if step == "promo_use":
        states.pop(uid, None)
        code = t.upper()
        pr = one("SELECT * FROM promocodes WHERE code=?", code)
        if not pr:
            return await m.answer("❌ Bunday promocode topilmadi.", reply_markup=menu(uid))
        if pr["used_count"] >= pr["max_uses"]:
            return await m.answer("⚠️ Promocode tugadi.", reply_markup=menu(uid))
        if one("SELECT 1 FROM promo_uses WHERE code=? AND user_id=?", code, uid):
            return await m.answer("❌ Siz bu promocodedan allaqachon foydalangansiz.", reply_markup=menu(uid))
        q("INSERT INTO promo_uses(code,user_id) VALUES(?,?)", code, uid)
        q("UPDATE promocodes SET used_count=used_count+1 WHERE code=?", code)
        som_val = int(pr["som_amount"] or 0) if "som_amount" in pr.keys() else 0
        if som_val > 0:
            q("UPDATE users SET balance=balance+? WHERE id=?", som_val, uid)
            u_now = one("SELECT balance FROM users WHERE id=?", uid)
            msg = (
                f"✅ Promocode qabul qilindi!\n"
                f"💵 Balansingizga <b>+{som_val} so'm</b> qo'shildi!\n"
                f"💰 Yangi balansingiz: <b>{u_now['balance']} so'm</b>"
            )
            return await m.answer(msg, reply_markup=menu(uid))
        msg = (
            f"✅ Promocode qabul qilindi!\n"
            f"🎁 Sovg'a: <b>{html.escape(pr['item'])}</b>\n\n"
            f"Agar spam bo'lsangiz {STARS_GROUP} guruhga qo'shilib, "
            f"@Crypto_saIIer yoki {OWNER} ni atmetka qilib \"stars yechmoqchidim\" deb yozing. "
            f"Adminlar ko'rib tasdiqlagandan keyin balansingizga avtomatik stars tushadi!"
        )
        return await m.answer(msg, reply_markup=menu(uid))

    if step == "ap_anons" and has_rank(uid, "kichik"):
        states.pop(uid)
        sent = 0
        for u in many("SELECT id FROM users WHERE banned=0"):
            try:
                await m.bot.copy_message(u["id"], m.chat.id, m.message_id)
                sent += 1
                await asyncio.sleep(0.05)
            except Exception:
                pass
        return await m.answer(f"📣 Anons yuborildi: {sent} ta foydalanuvchiga.", reply_markup=apanel_kb(get_rank(uid)))

    if step == "ap_chat_anons" and has_rank(uid, "kotta"):
        states.pop(uid)
        me = await m.bot.me()
        sent = 0
        skipped = 0
        for chat_id in all_admin_chat_ids():
            try:
                member = await m.bot.get_chat_member(chat_id, me.id)
                if member.status not in ("administrator", "creator"):
                    skipped += 1
                    continue
                await m.bot.copy_message(chat_id, m.chat.id, m.message_id)
                sent += 1
                await asyncio.sleep(0.1)
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after)
                try:
                    await m.bot.copy_message(chat_id, m.chat.id, m.message_id)
                    sent += 1
                except Exception:
                    skipped += 1
            except Exception as e:
                print(f"Guruh/kanal anons xatosi ({chat_id}): {e}")
                skipped += 1
        return await m.answer(
            f"📢 Guruh va kanallarga anons yuborildi: <b>{sent}</b> ta (o'tkazib yuborildi: {skipped}).",
            reply_markup=apanel_kb(get_rank(uid))
        )

    if step == "ap_pts" and has_rank(uid, "kichik"):
        states.pop(uid)
        parts = t.split()
        if len(parts) != 3 or not all(x.lstrip("-").isdigit() for x in parts):
            return await m.answer("Format: <code>konkurs_id orin ball</code>", reply_markup=apanel_kb(get_rank(uid)))
        cid, num, val = map(int, parts)
        c = one("SELECT * FROM contests WHERE id=?", cid)
        ps = players(cid) if c else []
        if not c or not 1 <= num <= len(ps):
            return await m.answer("Konkurs yoki o'rin topilmadi.", reply_markup=apanel_kb(get_rank(uid)))
        pid = ps[num - 1]["id"]
        delta = abs(val) if data == "add" else -abs(val)
        q("UPDATE players SET bonus=bonus+? WHERE id=?", delta, pid)
        await refresh_player_card(m.bot, pid)
        await refresh(m.bot, cid)
        return await m.answer(f"✅ Ball o'zgartirildi ({delta:+d}).", reply_markup=apanel_kb(get_rank(uid)))

    if step == "ap_bal_edit" and has_rank(uid, "kichik"):
        states.pop(uid)
        parts = t.split()
        if len(parts) != 2 or not (parts[1][1:] if parts[1][:1] in ("+", "-") else parts[1]).isdecimal():
            return await m.answer("Format: <code>@username summa</code>", reply_markup=apanel_kb(get_rank(uid)))
        target = resolve_user(parts[0])
        if not target:
            return await m.answer("❌ Foydalanuvchi topilmadi.", reply_markup=apanel_kb(get_rank(uid)))
        delta = int(parts[1])
        q("UPDATE users SET balance=MAX(0, balance+?) WHERE id=?", delta, target["id"])
        u_now = one("SELECT balance FROM users WHERE id=?", target["id"])
        return await m.answer(
            f"✅ Balans yangilandi ({delta:+d} so'm). Yangi balans: <b>{u_now['balance']} so'm</b>",
            reply_markup=apanel_kb(get_rank(uid))
        )

    if step == "ap_ref_edit" and has_rank(uid, "kichik"):
        states.pop(uid)
        parts = t.split()
        if len(parts) < 2 or not parts[1].lstrip("+-").isdigit():
            return await m.answer("Format: <code>@username soni [balans_delta]</code> (masalan: <code>@user 3</code> yoki <code>@user -3</code>)", reply_markup=apanel_kb(get_rank(uid)))
        target = resolve_user(parts[0])
        if not target:
            return await m.answer("❌ Foydalanuvchi topilmadi.", reply_markup=apanel_kb(get_rank(uid)))
        raw_num = parts[1]
        if raw_num.startswith(("+", "-")):
            ref_delta = int(raw_num)
        elif data == "sub":
            ref_delta = -abs(int(raw_num))
        else:
            ref_delta = abs(int(raw_num))
        bal_delta = 0
        if len(parts) >= 3 and parts[2].lstrip("+-").isdigit():
            bal_delta = int(parts[2])
        q("UPDATE users SET ref_count=MAX(0, ref_count+?), balance=MAX(0, balance+?) WHERE id=?",
          ref_delta, bal_delta, target["id"])
        u_now = one("SELECT ref_count, balance FROM users WHERE id=?", target["id"])
        return await m.answer(
            f"✅ Referal yangilandi ({ref_delta:+d}).\n"
            f"Yangi ref: <b>{u_now['ref_count']} ta</b> | Balans: <b>{u_now['balance']} so'm</b>",
            reply_markup=apanel_kb(get_rank(uid))
        )

    if step == "ap_disc_custom" and has_rank(uid, "kichik"):
        if not t.isdigit() or not 0 <= int(t) <= 100:
            return await m.answer("0 dan 100 gacha foiz kiriting.")
        pct = int(t)
        states[uid] = ("ap_disc_dur", {"code": data, "pct": pct})
        return await m.answer("Chegirma muddatini kiriting (<code>kun:soat:minut</code>, 0:0:0 = cheksiz):")

    if step == "ap_disc_dur" and has_rank(uid, "kichik"):
        states.pop(uid)
        secs = parse_dhm(t)
        if secs is None:
            return await m.answer("Format: <code>kun:soat:minut</code>", reply_markup=apanel_kb(get_rank(uid)))
        expires = int(time.time()) + secs if secs else 0
        if data["code"] == "all":
            if data["pct"] == 0:
                q("DELETE FROM shop_discounts")
                return await m.answer("✅ Barcha chegirmalar bekor qilindi (0%).", reply_markup=apanel_kb(get_rank(uid)))
            q("INSERT OR REPLACE INTO shop_discounts(code,percent,expires) VALUES('all',?,?)",
              data["pct"], expires)
            return await m.answer(f"✅ Hamma mahsulotlarga <b>{data['pct']}%</b> chegirma saqlandi!", reply_markup=apanel_kb(get_rank(uid)))
        if data["pct"] == 0:
            q("DELETE FROM shop_discounts WHERE code=?", data["code"])
            return await m.answer("✅ Chegirma bekor qilindi (0%).", reply_markup=apanel_kb(get_rank(uid)))
        q("INSERT OR REPLACE INTO shop_discounts(code,percent,expires) VALUES(?,?,?)",
          data["code"], data["pct"], expires)
        return await m.answer(f"✅ Chegirma saqlandi: {data['pct']}%.", reply_markup=apanel_kb(get_rank(uid)))

    if step == "ap_promo_som_amt" and has_rank(uid, "kichik"):
        if not t.isdigit() or int(t) < 1:
            return await m.answer("Musbat son kiriting (masalan: 5000).")
        som_val = int(t)
        states[uid] = ("ap_promo_new", {"item": f"{som_val} so'm", "som": som_val})
        return await m.answer(f"Sovg'a: <b>{som_val} so'm</b>\nYuboring: <code>KOD limit</code> (masalan: BONUS5K 10)")

    if step == "ap_promo_custom_item" and has_rank(uid, "kichik"):
        states[uid] = ("ap_promo_new", {"item": t[:120], "som": 0})
        return await m.answer(f"Sovg'a: <b>{html.escape(t[:120])}</b>\nYuboring: <code>KOD limit</code> (masalan: GIFT10 5)")

    if step == "ap_promo_new" and has_rank(uid, "kichik"):
        states.pop(uid)
        parts = t.split()
        if len(parts) != 2 or not parts[1].isdigit() or int(parts[1]) < 1:
            return await m.answer("Format: <code>KOD limit</code> (masalan: VIP2026 5)", reply_markup=apanel_kb(get_rank(uid)))
        code = parts[0].upper()
        limit_n = int(parts[1])
        if isinstance(data, dict):
            item_txt, som_val = data["item"], int(data.get("som", 0))
        else:
            item_txt, som_val = str(data), 0
        q("INSERT OR REPLACE INTO promocodes(code,item,max_uses,used_count,som_amount) VALUES(?,?,?,0,?)",
          code, item_txt, limit_n, som_val)
        return await m.answer(f"✅ Promocode yaratildi: <b>{code}</b> — {html.escape(item_txt)} ({limit_n} ta)",
                              reply_markup=apanel_kb(get_rank(uid)))

    if step == "ap_gate_add" and has_rank(uid, "orta") and invite_link(t):
        states[uid] = ("ap_gate_fwd", invite_link(t))
        return await m.answer(ASK_FORWARD)

    if step == "ap_gate_fwd" and has_rank(uid, "orta"):
        ch = await private_channel(m)
        if not ch:
            return await m.answer("Kanal aniqlanmadi. Botni admin qilib, kanaldan post forward qiling (/cancel).")
        states.pop(uid)
        q("INSERT OR REPLACE INTO bot_gates(chat_id,username,title,active) VALUES(?,?,?,1)", ch.id, data, ch.title)
        return await m.answer("✅ Majburiy kirish kanali qo'shildi.", reply_markup=apanel_kb(get_rank(uid)))

    if step == "ap_gate_add" and has_rank(uid, "orta"):
        states.pop(uid)
        try:
            ch = await m.bot.get_chat(t if t.startswith("@") else "@" + t.rstrip("/").split("/")[-1])
            uname = f"@{ch.username}" if ch.username else t
            q("INSERT OR REPLACE INTO bot_gates(chat_id,username,title,active) VALUES(?,?,?,1)", ch.id, uname, ch.title or uname)
            return await m.answer("✅ Majburiy kirish kanali qo'shildi.", reply_markup=apanel_kb(get_rank(uid)))
        except Exception:
            return await m.answer("❌ Kanal topilmadi.", reply_markup=apanel_kb(get_rank(uid)))

    if step == "ap_admin_add" and has_rank(uid, "kotta"):
        states.pop(uid)
        parts = t.split()
        if len(parts) != 2 or not parts[0].isdigit() or parts[1].lower() not in ("kichik", "orta", "kotta"):
            return await m.answer("Format: user_id kichik|orta|kotta", reply_markup=apanel_kb(get_rank(uid)))
        q("INSERT OR REPLACE INTO bot_admins(user_id,rank,added_by) VALUES(?,?,?)", int(parts[0]), parts[1].lower(), uid)
        return await m.answer("✅ Admin qo'shildi.", reply_markup=apanel_kb(get_rank(uid)))

    if step == "ap_user_ban" and has_rank(uid, "kotta"):
        states.pop(uid)
        parts = t.split()
        if len(parts) != 2 or not parts[0].isdigit():
            return await m.answer("Format: user_id 1|0", reply_markup=apanel_kb(get_rank(uid)))
        q("UPDATE users SET banned=? WHERE id=?", 1 if parts[1] == "1" else 0, int(parts[0]))
        return await m.answer("✅ User holati yangilandi.", reply_markup=apanel_kb(get_rank(uid)))

    if step == "channel":
        try:
            fwd = getattr(m.forward_origin, "chat", None)
            chat = await m.bot.get_chat(fwd.id if fwd else t if t.startswith("@") else "@" + t.rstrip("/").split("/")[-1])
            if chat.type != "channel":
                raise ValueError
        except Exception:
            return await m.answer("Kanal topilmadi.")
        if not await is_admin(m.bot, chat.id, uid):
            return await m.answer("Siz yoki bot kanalda admin emassiz.")
        q("INSERT OR IGNORE INTO channels(id,title) VALUES(?,?)", chat.id, chat.title)
        return await ask_next(m, uid, data, chat.id)

    if step == "winners":
        if not t.isdigit() or not 1 <= int(t) <= 50:
            return await m.answer("1 dan 50 gacha son yozing.")
        n = int(t)
        if data["kind"] == "nft":
            states[uid] = ("nft_prize", {**data, "winners": n, "prizes": []})
            return await m.answer("1-o'ringa qanaqa sovg'a berilsin?")
        states[uid] = ("prize", {**data, "winners": n})
        return await m.answer("Sovrin nima? (yo'q bo'lsa - yozing)")

    if step == "nft_prize":
        prizes = [*data["prizes"], t]
        if len(prizes) < data["winners"]:
            states[uid] = ("nft_prize", {**data, "prizes": prizes})
            return await m.answer(f"{len(prizes) + 1}-o'ringa qanaqa sovg'a berilsin?")
        states[uid] = ("rules", {**data, "prize": "\n".join(prizes)})
        return await m.answer("Qo'shimcha shartlar bo'lsa yozing. Yo'q bo'lsa: -")

    if step == "prize":
        prize_val = "" if t == "-" else t[:200]
        if data["kind"] == "random":
            states[uid] = ("max_players", {**data, "prize": prize_val})
            return await m.answer("Nechta odam kirganda konkurs STOP bo'lsin? (Masalan: 50)")
        states[uid] = ("rules", {**data, "prize": prize_val})
        return await m.answer("Qo'shimcha shartlar bo'lsa yozing. Yo'q bo'lsa: -")

    if step == "max_players":
        if not t.isdigit() or not 1 <= int(t) <= 10000:
            return await m.answer("1 dan 10000 gacha son yozing.")
        states[uid] = ("rules", {**data, "max_players": int(t)})
        return await m.answer("Qo'shimcha shartlar bo'lsa yozing. Yo'q bo'lsa: -")

    if step == "rules":
        if len(t) > 2000:
            return await m.answer("2000 belgigacha yozing.")
        states[uid] = ("duration", {**data, "rules": "" if t == "-" else t})
        return await m.answer("Qachon tugasin? Format <b>kun:soat:minut</b> (masalan: 1:12:0 yoki 0:0:0 = qo'lda)")

    if step == "duration":
        secs = parse_dhm(t)
        if secs is None:
            return await m.answer("Noto'g'ri format. Masalan: 2:0:0 (2 kun) yoki 0:5:30 yoki 0:0:0")
        states[uid] = ("custom_post", {**data, "secs": secs})
        return await m.answer(
            "📝 <b>Endi kanalga joylanadigan postni yuboring</b> (matn, rasm, video yoki GIF).\n"
            "Post tagida ishtirokchilar soni avtomatik hisoblanadi.\n\n"
            "Standart post kerak bo'lsa: <b>-</b> yozing."
        )

    if step == "custom_post":
        states.pop(uid, None)
        if not await is_admin(m.bot, data["chat"], uid):
            return await m.answer("Siz admin emassiz.")
        custom_text, custom_media, custom_media_type = "", "", ""
        if m.photo:
            custom_media = m.photo[-1].file_id
            custom_media_type = "photo"
            custom_text = m.html_text or ""
        elif m.video:
            custom_media = m.video.file_id
            custom_media_type = "video"
            custom_text = m.html_text or ""
        elif m.animation:
            custom_media = m.animation.file_id
            custom_media_type = "animation"
            custom_text = m.html_text or ""
        elif t and t != "-":
            custom_text = m.html_text or html.escape(t)
        try:
            create_data = {k: v for k, v in data.items() if k != "prizes"}
            cid = await create(
                m.bot,
                owner=uid,
                custom_text=custom_text,
                custom_media=custom_media,
                custom_media_type=custom_media_type,
                **create_data
            )
        except Exception as e:
            print("Post joylashda xato:", e)
            return await m.answer("Post chiqmadi. Botga post yozish huquqini bering.")
        if data["kind"] in ("nft", "vote"):
            warning = await comment_warning(m.bot, data["chat"])
            if warning:
                await m.answer(warning)
        return await m.answer(f"Tayyor ✅ Kanalga joylandi (#{cid}).", reply_markup=menu(uid))

    if step == "ball":
        parts = t.split()
        try:
            if len(parts) == 2:
                num, amount, kind_b = int(parts[0]), int(parts[1]), "b"
            elif len(parts) == 3:
                num, kind_b, amount = int(parts[0]), parts[1].lower(), int(parts[2])
            else:
                raise ValueError
        except ValueError:
            return await m.answer("Masalan: 1 s 2 yoki 1 10")
        cid = data["cid"]
        c = one("SELECT * FROM contests WHERE id=? AND active=1", cid)
        ps = players(cid)
        if not c or not await is_admin(m.bot, c["chat"], uid) or not 1 <= num <= len(ps):
            return await m.answer("Mumkin emas.")
        pid = ps[num - 1]["id"]
        if kind_b in ("s", "star", "stars"):
            q("UPDATE players SET stars=MAX(0, stars+?) WHERE id=?", amount, pid)
        elif kind_b in ("r", "reaksiya"):
            q("UPDATE players SET reactions=MAX(0, MIN(?, reactions+?)) WHERE id=?", MAX_REACTIONS, amount, pid)
        elif kind_b in ("k", "komment"):
            q("UPDATE players SET comments=MAX(0, MIN(?, comments+?)) WHERE id=?", MAX_COMMENTS, amount, pid)
        else:
            q("UPDATE players SET bonus=bonus+? WHERE id=?", amount, pid)
        states.pop(uid)
        await refresh_player_card(m.bot, pid)
        await refresh(m.bot, cid)
        return await m.answer("Ball qo'shildi ✅")

    if step == "sponsor" and invite_link(t):
        states[uid] = ("sponsor_fwd", (data, invite_link(t)))
        return await m.answer(ASK_FORWARD)

    if step == "sponsor_fwd":
        chat_id, link = data
        ch = await private_channel(m)
        if not ch or not await is_admin(m.bot, chat_id, uid):
            return await m.answer("Kanal aniqlanmadi. Botni admin qilib, kanaldan post forward qiling (/cancel).")
        states.pop(uid)
        q("INSERT OR REPLACE INTO sponsors VALUES(?,?,?)", chat_id, ch.id, link)
        return await panel(m, m.bot, chat_id)

    if step == "sponsor":
        try:
            other = await m.bot.get_chat(t)
        except Exception:
            return await m.answer("Kanal topilmadi.")
        me = await m.bot.me()
        if not t.startswith("@") or not await is_admin(m.bot, other.id, me.id):
            return await m.answer("Botni kanalga admin qiling.")
        q("INSERT OR IGNORE INTO sponsors VALUES(?,?,?)", data, other.id, t)
        states.pop(uid)
        return await panel(m, m.bot, data)


@dp.callback_query(F.data.startswith("vote:"))
async def vote(cq: CallbackQuery):
    p = one("SELECT * FROM players WHERE id=?", int(cq.data[5:]))
    c = p and one("SELECT * FROM contests WHERE id=? AND active=1", p["contest"])
    if not c:
        return await cq.answer("Battle tugagan.", show_alert=True)
    if not await subscribed(cq.bot, c["chat"], cq.from_user.id):
        return await cq.answer(("Obuna bo'ling: kanal" + sponsor_text(c["chat"]))[:190], show_alert=True)
    if not one("SELECT 1 FROM verified WHERE user=?", cq.from_user.id):
        return await cq.answer(url=f"https://t.me/{BOT_NAME}?start=cap")
    who = f"@{p['username']}" if p["username"] else p["name"]
    try:
        q("INSERT INTO votes VALUES(?,?,?)", c["id"], cq.from_user.id, p["id"])
    except sqlite3.IntegrityError:
        prev = one(
            "SELECT pl.username, pl.name FROM votes v JOIN players pl ON pl.id=v.player WHERE v.contest=? AND v.voter=?",
            c["id"], cq.from_user.id
        )
        if prev:
            who = f"@{prev['username']}" if prev["username"] else prev["name"]
        return await cq.answer(f"Siz {who} shu odamga ovoz bergansiz."[:190], show_alert=True)
    await cq.answer(f"Siz {who} ga ovoz berdingiz ❤️"[:190], show_alert=True)
    await later_player(cq.bot, p["id"])
    await later(cq.bot, c["id"])


async def my_channels(bot, uid):
    return [ch for ch in many("SELECT * FROM channels") if await is_admin(bot, ch["id"], uid)]


@dp.callback_query()
async def buttons(cq: CallbackQuery):
    uid, data, bot = cq.from_user.id, cq.data, cq.bot
    if cq.message.chat.type != "private":
        return await cq.answer()
    if is_banned(uid):
        return await cq.answer("Bloklangansiz.", show_alert=True)
    register_user(cq.from_user)
    await cq.answer()
    send = cq.message.answer
    old_state = states.pop(uid, None)

    if data == "check_gates":
        missing = await check_bot_gates(bot, uid)
        if missing:
            states[uid] = old_state or ("pending_start", "")
            broken = [g["username"] for g in missing if isinstance(g, dict)]
            text = "Hali barcha kanallarga obuna bo'lmadingiz."
            if broken:
                text = "Bot bu kanaldagi obunani tekshira olmayapti (bot kanalda admin emas): " + ", ".join(broken)
            return await send(text, reply_markup=gates_markup(missing))
        arg = old_state[1] if old_state and old_state[0] == "pending_start" else ""
        return await proceed(cq.message.model_copy(update={"from_user": cq.from_user}).as_(bot), arg)

    if data == "lang_menu":
        return await send(PICK_LANG, reply_markup=lang_kb())

    if data == "back":
        return await send(WELCOME, reply_markup=menu(uid))

    if data == "ref_menu":
        u = one("SELECT balance, ref_count FROM users WHERE id=?", uid)
        bal = u["balance"] if u else 0
        rc = u["ref_count"] if u else 0
        text = (
            f"🔗 <b>Referal menyu</b>\n"
            f"👥 Taklif qilinganlar: <b>{rc} ta</b>\n"
            f"💰 Yig'ilgan summa: <b>{bal} so'm</b> (+{REF_BONUS} so'm/referal)\n\n"
            f"Havola:\nhttps://t.me/{BOT_NAME}?start=ref_{uid}"
        )
        return await send(text, reply_markup=back([b("🏆 Ref Top", "ref_top")]), disable_web_page_preview=True)

    if data == "tops_menu":
        kb = Markup(inline_keyboard=[
            [b("👥 Referal top", "ref_top", style="success")],
            [b("⭐ Yigilgan starslar top", "stars_top", style="primary")],
            [b("💰 Yigilgan pullar top", "money_top", style="primary")],
            [b(BACK, "back")],
        ])
        return await send("🏆 <b>Qaysi topni ko'rmoqchisiz?</b>", reply_markup=kb)

    if data == "ref_top":
        return await send(ref_top_text(10), reply_markup=back([b("⬅️ Toplar", "tops_menu", style="primary")]))

    if data == "stars_top":
        return await send(stars_top_text(10), reply_markup=back([b("⬅️ Toplar", "tops_menu", style="primary")]))

    if data == "money_top":
        return await send(money_top_text(10), reply_markup=back([b("⬅️ Toplar", "tops_menu", style="primary")]))

    if data == "promo_use":
        states[uid] = ("promo_use", None)
        return await send("🎟 Promocode ni kiriting:")

    if data == "shop":
        u = one("SELECT balance FROM users WHERE id=?", uid)
        bal = u["balance"] if u else 0
        rows = []
        for idx, (code, (label, _)) in enumerate(SHOP_ITEMS.items()):
            pr_val, disc = item_price(code)
            txt = f"{label} — {pr_val} so'm" + (f" (-{disc}%)" if disc else "")
            btn_style = "success" if disc else ("primary" if idx % 2 == 0 else "primary")
            rows.append([b(txt, f"buy:{code}", style=btn_style)])
        rows.append([b("💸 Kerakmas pullar", "donate_start", style="danger")])
        rows.append([b("⭐ Kerakmas starslar", "dstar_start", style="primary")])
        rows.append([b(BACK, "back")])
        return await send(f"🏪 <b>Do'kon</b>\n💰 Balansingiz: <b>{bal} so'm</b>", reply_markup=Markup(inline_keyboard=rows))

    if data == "donate_start":
        kb = Markup(inline_keyboard=[[
            b("✅ Ha", "donate_yes", style="success"),
            b("❌ Yo'q", "donate_no", style="danger"),
        ]])
        return await send("💸 <b>Kerakmas pullar — o'zingiz summani tanlab yuboring</b>\n\nAniq pulingizni bot uchun berasizmi?", reply_markup=kb)

    if data == "donate_no":
        return await send("❌ Rad etildi / bekor qilindi.", reply_markup=back())

    if data == "donate_yes":
        u = one("SELECT balance FROM users WHERE id=?", uid)
        bal = u["balance"] if u else 0
        if bal <= 0:
            return await send("❌ Balansingizda pul yo'q (0 so'm).", reply_markup=back())
        states[uid] = ("donate_amount", None)
        return await send(f"💰 Necha so'm bermoqchisiz? (Balansingiz: <b>{bal} so'm</b>)\nBekor qilish: /cancel")

    if data.startswith("donate_confirm:"):
        try:
            await cq.message.edit_reply_markup(reply_markup=None)
        except Exception:
            return
        raw_amt = data.split(":", 1)[1]
        if not raw_amt.isdigit() or int(raw_amt) < 1:
            return await send("❌ Noto'g'ri summa.", reply_markup=back())
        amount = int(raw_amt)
        target = one("SELECT id, username, name FROM users WHERE LOWER(username)='vmzhs'")
        if not target:
            return await send("❌ Hozircha o'tkazma amalga oshirilmadi, keyinroq urinib ko'ring.", reply_markup=back())
        if int(target["id"]) == uid:
            return await send("❌ O'zingizga o'tkazib bo'lmaydi.", reply_markup=back())
        if not q("UPDATE users SET balance=balance-? WHERE id=? AND balance>=?", amount, uid, amount).rowcount:
            return await send("❌ Balansingizda yetarli pul yo'q.", reply_markup=back())
        q("UPDATE users SET balance=balance+? WHERE id=?", amount, target["id"])
        q("INSERT INTO money_donations(user_id, amount, created) VALUES(?,?,?)", uid, amount, int(time.time()))
        target_now = one("SELECT balance FROM users WHERE id=?", target["id"])
        sender_uname = await fetch_username(bot, uid)
        sender_lbl = f"@{sender_uname}" if sender_uname else html.escape(cq.from_user.full_name[:30])
        try:
            await bot.send_message(
                target["id"],
                f"💸 <b>Kerakmas pullar — yangi o'tkazma!</b>\n\n"
                f"👤 Kimdan: {sender_lbl} (TG-ID: <code>{uid}</code>)\n"
                f"💰 Summa: <b>{amount} so'm</b>\n"
                f"💳 Yangi balansingiz: <b>{target_now['balance']} so'm</b>"
            )
        except Exception as e:
            print("Vmzhs ga donate xabari yuborilmadi:", e)
        return await send(f"✅ Rahmat! <b>{amount} so'm</b> bot uchun muvaffaqiyatli qabul qilindi.", reply_markup=menu(uid))

    if data == "dstar_start":
        kb = Markup(inline_keyboard=[[
            b("✅ Ha", "dstar_yes", style="success"),
            b("❌ Yo'q", "dstar_no", style="danger"),
        ]])
        return await send("⭐ <b>Kerakmas starslar</b>\n\nAniq kerak emas stars prosta tak berasizmi?", reply_markup=kb)

    if data == "dstar_no":
        return await send("❌ Rad etildi / bekor qilindi.", reply_markup=back())

    if data == "dstar_yes":
        states[uid] = ("donate_stars_amt", None)
        return await send("⭐ Nechta Telegram Stars bermoqchisiz? (masalan: 15, 50, 100)\nBekor qilish: /cancel")

    if data.startswith("dstar_pay:"):
        try:
            await cq.message.edit_reply_markup(reply_markup=None)
        except Exception:
            return
        raw_amt = data.split(":", 1)[1]
        if not raw_amt.isdigit() or not 1 <= int(raw_amt) <= 10000:
            return await send("❌ Noto'g'ri miqdor.", reply_markup=back())
        amount = int(raw_amt)
        await bot.send_invoice(
            chat_id=uid,
            title=f"⭐ {amount} Stars",
            description="Bot uchun kerakmas starslar",
            payload=f"dstar:{uid}:{amount}",
            currency="XTR",
            prices=[LabeledPrice(label=f"{amount} Stars", amount=amount)],
        )
        return

    if data.startswith(("buy:", "buyok:")):
        parts = data.split(":")
        code = parts[1]
        if code not in SHOP_ITEMS:
            return await send("Mahsulot topilmadi.")
        item_name, _ = SHOP_ITEMS[code]
        price, _ = item_price(code)
        u = one("SELECT balance FROM users WHERE id=?", uid)
        bal = u["balance"] if u else 0
        if bal < price:
            return await send(f"❌ Balans yetarli emas ({bal}/{price} so'm).", reply_markup=back())
        if parts[0] == "buy":
            return await send(
                f"🛒 Sotib olishni tasdiqlaysizmi?\n\n<b>{item_name}</b>\nNarxi: <b>{price} so'm</b>",
                reply_markup=Markup(inline_keyboard=[[
                    b("✅ Ha, sotib olaman", f"buyok:{code}:{price}", style="success"),
                    b("❌ Yo'q, bekor", "shop", style="danger")]]))
        # tugmalarni olib tashlaymiz: ikki marta bosilsa ikki marta yechilmasin
        try:
            await cq.message.edit_reply_markup(reply_markup=None)
        except Exception:
            return
        if parts[2] != str(price):
            return await send("Narx o'zgardi, qaytadan tanlang.", reply_markup=back())
        if not q("UPDATE users SET balance=balance-? WHERE id=? AND balance>=?", price, uid, price).rowcount:
            return
        order_id = q(
            "INSERT INTO shop_orders(user_id,item,price,created,status) VALUES(?,?,?,?,'pending')",
            uid, item_name, price, int(time.time())
        ).lastrowid
        uname = await fetch_username(bot, uid)
        buyer_label = f"@{uname}" if uname else f"username yo'q (TG-ID: <code>{uid}</code>)"
        order_kb = Markup(inline_keyboard=[[
            b("✅ Ha", f"ord_ok:{order_id}", style="success"),
            b("❌ Yo'q", f"ord_no:{order_id}", style="danger"),
        ]])
        order_text = (
            f"🛒 <b>Yangi zakaz keldi! (#{order_id})</b>\n\n"
            f"👤 Xaridor: {buyer_label}\n"
            f"🎁 Mahsulot: <b>{html.escape(item_name)}</b>\n"
            f"💰 Narxi: <b>{price} so'm</b>\n\n"
            f"Tasdiqlaysizmi?"
        )
        for oid in get_order_admins():
            try:
                await bot.send_message(oid, order_text, reply_markup=order_kb)
            except Exception as e:
                print(f"Zakaz xabari yuborilmadi ({oid}): {e}")
        return await send(
            f"✅ Xarid qilindi: <b>{item_name}</b> (-{price} so'm).\n\n"
            f"Agar spam bo'lsangiz {STARS_GROUP} guruhga qo'shilib, "
            f"@Crypto_saIIer yoki {OWNER} ni atmetka qilib \"stars yechmoqchidim\" deb yozing. "
            f"Adminlar ko'rib tasdiqlagandan keyin balansingizga avtomatik stars tushadi!",
            reply_markup=menu(uid)
        )

    if data.startswith(("ord_ok:", "ord_no:")):
        if uid not in get_order_admins() and not has_rank(uid, "kotta"):
            return await send("⛔ Bu tugma faqat zakaz adminlari uchun.")
        is_ok = data.startswith("ord_ok:")
        order_id = int(data.split(":")[1])
        ord_row = one("SELECT * FROM shop_orders WHERE id=?", order_id)
        if not ord_row:
            return await send("❌ Zakaz topilmadi.")
        if (ord_row["status"] or "pending") != "pending":
            try:
                await cq.message.edit_reply_markup(reply_markup=None)
            except Exception:
                pass
            return await send(f"ℹ️ Zakaz #{order_id} allaqachon ko'rib chiqilgan ({ord_row['status']}).")
        new_status = "approved" if is_ok else "rejected"
        if not q("UPDATE shop_orders SET status=? WHERE id=? AND COALESCE(status,'pending')='pending'", new_status, order_id).rowcount:
            return
        try:
            await cq.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        buyer_id = int(ord_row["user_id"])
        uname = await fetch_username(bot, buyer_id)
        if is_ok:
            if uname:
                res_text = (
                    f"✅ <b>Zakaz #{order_id} tasdiqlandi!</b>\n\n"
                    f"👤 Xaridor: @{uname} (TG-ID: <code>{buyer_id}</code>)\n"
                    f"🎁 Mahsulot: <b>{html.escape(ord_row['item'])}</b>\n"
                    f"💰 Narxi: <b>{ord_row['price']} so'm</b>"
                )
                try:
                    await bot.send_message(
                        buyer_id,
                        f"✅ Zakazingiz (#{order_id} — <b>{html.escape(ord_row['item'])}</b>) tasdiqlandi! "
                        f"Adminlar tez orada siz bilan bog'lanishadi."
                    )
                except Exception as e:
                    print("Xaridorga xabar yuborilmadi:", e)
            else:
                res_text = (
                    f"✅ <b>Zakaz #{order_id} tasdiqlandi!</b>\n\n"
                    f"👤 Xaridor: username yo'q (TG-ID: <code>{buyer_id}</code>)\n"
                    f"🎁 Mahsulot: <b>{html.escape(ord_row['item'])}</b>\n"
                    f"💰 Narxi: <b>{ord_row['price']} so'm</b>\n\n"
                    f"⚠️ Xaridorda username yo'q — bot unga ogohlantirish yubordi."
                )
                try:
                    await bot.send_message(
                        buyer_id,
                        "⚠️ Iltimos, username qo'ying, bo'lmasa adminlar sizga bog'lana olmaydi va sovg'a bera olmaydi!"
                    )
                except Exception as e:
                    print("Xaridorga username ogohlantirishi yuborilmadi:", e)
        else:
            q("UPDATE users SET balance=balance+? WHERE id=?", ord_row["price"], buyer_id)
            buyer_label = f"@{uname}" if uname else "username yo'q"
            res_text = (
                f"❌ <b>Zakaz #{order_id} rad etildi!</b>\n\n"
                f"👤 Xaridor: {buyer_label} (TG-ID: <code>{buyer_id}</code>)\n"
                f"🎁 Mahsulot: <b>{html.escape(ord_row['item'])}</b>\n"
                f"💰 Narxi: <b>{ord_row['price']} so'm</b> (balansga qaytarildi)"
            )
            try:
                await bot.send_message(
                    buyer_id,
                    f"❌ Zakazingiz (#{order_id} — <b>{html.escape(ord_row['item'])}</b>) rad etildi. "
                    f"{ord_row['price']} so'm balansingizga qaytarildi."
                )
            except Exception as e:
                print("Xaridorga rad xabari yuborilmadi:", e)
        try:
            await cq.message.edit_text(res_text)
        except Exception:
            await send(res_text)
        return

    if data == "apanel_open":
        if uid in ADMIN_BUTTON_IDS:
            authed_ap.add(uid)
        if uid not in authed_ap or get_rank(uid) == "none":
            states[uid] = ("auth_pass", None)
            return await send("🔐 Admin panel parolini kiriting:")
        rank = get_rank(uid)
        return await send(f"🛡 <b>Admin Panel</b>\nRank: <b>{rank}</b>", reply_markup=apanel_kb(rank))

    if data.startswith("ap:"):
        if uid in ADMIN_BUTTON_IDS:
            authed_ap.add(uid)
        if uid not in authed_ap or get_rank(uid) == "none":
            states[uid] = ("auth_pass", None)
            return await send("🔐 Admin panel parolini kiriting:")
        rank = get_rank(uid)
        parts = data.split(":")
        sub = parts[1]
        if sub == "stats":
            return await send(
                f"📊 <b>Statistika</b>\n{stats_text()}\n"
                f"💎 Faol NFT: {count('contests WHERE active=1 AND kind=?', 'nft')}\n"
                f"🛒 Buyurtmalar: {count('shop_orders')}\n👮 Adminlar: {count('bot_admins')}",
                reply_markup=apanel_kb(rank)
            )
        if sub == "pt_add" and has_rank(uid, "kichik"):
            states[uid] = ("ap_pts", "add")
            return await send("Yuboring: <code>konkurs_id orin ball</code>")
        if sub == "pt_sub" and has_rank(uid, "kichik"):
            states[uid] = ("ap_pts", "sub")
            return await send("Yuboring: <code>konkurs_id orin ball</code>")
        if sub == "bal_edit" and has_rank(uid, "kichik"):
            states[uid] = ("ap_bal_edit", None)
            return await send("Yuboring: <code>@username +1000</code> yoki <code>@username -500</code>")
        if sub == "reftop" and has_rank(uid, "kichik"):
            return await send(ref_top_text(10), reply_markup=apanel_kb(rank))
        if sub == "stars_stats" and has_rank(uid, "kichik"):
            return await send(stars_top_text(30, title="Yigilgan Starslar hisoboti"), reply_markup=apanel_kb(rank))
        if sub == "ref_list" and has_rank(uid, "kichik"):
            page = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 0
            txt, kb = ref_list_view(page)
            try:
                return await cq.message.edit_text(txt, reply_markup=kb)
            except Exception:
                return await send(txt, reply_markup=kb)
        if sub == "ref_inv" and has_rank(uid, "kichik"):
            inv_id = int(parts[2])
            page = int(parts[3]) if len(parts) >= 4 and parts[3].isdigit() else 0
            txt, kb = ref_inviter_detail(inv_id, page)
            try:
                return await cq.message.edit_text(txt, reply_markup=kb)
            except Exception:
                return await send(txt, reply_markup=kb)
        if sub == "ref_who" and has_rank(uid, "kichik"):
            states[uid] = ("ap_ref_who", None)
            return await send("🔍 Qaysi foydalanuvchining chaqirganlarini ko'rmoqchisiz? <code>@username</code> yoki <code>TG-ID</code> yuboring:")
        if sub == "ref_edit" and has_rank(uid, "kichik"):
            kb = Markup(inline_keyboard=[
                [b("➕ Ref qo'shish", "ap:ref_add", style="success"), b("➖ Ref ayirish", "ap:ref_sub", style="danger")],
                [b("⬅️ Admin Panel", "apanel_open")],
            ])
            return await send(ref_top_text(10) + "\n\nAmalni tanlang:", reply_markup=kb)
        if sub in ("ref_add", "ref_sub") and has_rank(uid, "kichik"):
            mode = "add" if sub == "ref_add" else "sub"
            states[uid] = ("ap_ref_edit", mode)
            sign = "+" if mode == "add" else "-"
            return await send(
                ref_top_text(10)
                + f"\n\nYuboring: <code>@username soni [balans_delta]</code> (masalan: <code>@user 3</code> yoki <code>@user {sign}3 {sign}1500</code>)"
            )
        if sub == "disc" and has_rank(uid, "kichik"):
            items_list = list(SHOP_ITEMS.items())
            rows = [[b("🌍 Hamma narsaga chegirma", "ap:disc_p:all", style="success")]]
            for i in range(0, len(items_list), 2):
                pair = items_list[i:i + 2]
                rows.append([b(lbl, f"ap:disc_p:{code}", style="primary") for code, (lbl, _) in pair])
            rows.append([b("⬅️ Admin Panel", "apanel_open")])
            return await send("Qaysi mahsulotga chegirma qilamiz?", reply_markup=Markup(inline_keyboard=rows))
        if sub == "disc_p" and has_rank(uid, "kichik"):
            code = parts[2]
            kb = Markup(inline_keyboard=[
                [b("10%", f"ap:disc_d:{code}:10"), b("20%", f"ap:disc_d:{code}:20"), b("30%", f"ap:disc_d:{code}:30")],
                [b("50%", f"ap:disc_d:{code}:50"), b("70%", f"ap:disc_d:{code}:70"), b("0% (bekor)", f"ap:disc_d:{code}:0")],
                [b("✍️ Qo'lda %", f"ap:disc_c:{code}")],
            ])
            return await send("Chegirma foizini tanlang yoki qo'lda kiriting:", reply_markup=kb)
        if sub == "disc_c" and has_rank(uid, "kichik"):
            states[uid] = ("ap_disc_custom", parts[2])
            return await send("Chegirma foizini kiriting (0–100):")
        if sub == "disc_d" and has_rank(uid, "kichik"):
            code, pct = parts[2], int(parts[3])
            states[uid] = ("ap_disc_dur", {"code": code, "pct": pct})
            return await send("Chegirma muddatini kiriting (<code>kun:soat:minut</code>, 0:0:0 = cheksiz):")
        if sub == "promo_list" and has_rank(uid, "kichik"):
            promos = many("SELECT code, item, max_uses, used_count FROM promocodes ORDER BY rowid DESC")
            if not promos:
                return await send("🎟 Hali promocode yaratilmagan.", reply_markup=apanel_kb(rank))
            kb_rows = []
            for pr in promos:
                left = max(0, int(pr["max_uses"]) - int(pr["used_count"]))
                lbl = f"🎟 {pr['code']} ({pr['used_count']}/{pr['max_uses']} — qoldi: {left})"
                kb_rows.append([b(lbl, f"ap:promo_info:{pr['code']}", style="primary" if left > 0 else "danger")])
            kb_rows.append([b("⬅️ Admin Panel", "apanel_open")])
            txt = f"🎟 <b>Promocodlar hisoboti ({len(promos)} ta)</b>\n\nQaysi kodni kimlar kiritganini ko'rish uchun ustiga bosing:"
            try:
                return await cq.message.edit_text(txt, reply_markup=Markup(inline_keyboard=kb_rows))
            except Exception:
                return await send(txt, reply_markup=Markup(inline_keyboard=kb_rows))
        if sub == "promo_info" and has_rank(uid, "kichik"):
            code = data.split(":", 2)[2]
            pr = one("SELECT code, item, max_uses, used_count FROM promocodes WHERE code=?", code)
            if not pr:
                return await send("❌ Promocode topilmadi.", reply_markup=apanel_kb(rank))
            left = max(0, int(pr["max_uses"]) - int(pr["used_count"]))
            uses = many(
                """SELECT pu.user_id, u.username, u.name
                   FROM promo_uses pu
                   LEFT JOIN users u ON u.id = pu.user_id
                   WHERE pu.code=?
                   ORDER BY pu.rowid DESC""",
                code
            )
            lines = [
                f"🎟 <b>Promocode: {html.escape(pr['code'])}</b>",
                f"🎁 Sovg'a: <b>{html.escape(pr['item'])}</b>",
                f"📊 Ishlatilgan: <b>{pr['used_count']} / {pr['max_uses']}</b>",
                f"⏳ Qolgan: <b>{left} ta</b>\n",
            ]
            if uses:
                lines.append("<b>Kimlar kiritgan:</b>")
                for i, r in enumerate(uses, 1):
                    lines.append(f"{i}. {fmt_user_short(r['user_id'], r['username'], r['name'])}")
            else:
                lines.append("Hali hech kim kiritmagan.")
            kb = Markup(inline_keyboard=[
                [b("🗑 Promokodni o'chirish", f"ap:promo_del:{pr['code']}", style="danger")],
                [b("⬅️ Promokodlar", "ap:promo_list", style="primary")],
                [b("⬅️ Admin Panel", "apanel_open")],
            ])
            try:
                return await cq.message.edit_text("\n".join(lines), reply_markup=kb)
            except Exception:
                return await send("\n".join(lines), reply_markup=kb)
        if sub == "promo_del" and has_rank(uid, "kichik"):
            code = data.split(":", 2)[2]
            q("DELETE FROM promo_uses WHERE code=?", code)
            q("DELETE FROM promocodes WHERE code=?", code)
            kb = Markup(inline_keyboard=[
                [b("⬅️ Promokodlar", "ap:promo_list", style="primary")],
                [b("⬅️ Admin Panel", "apanel_open")],
            ])
            try:
                return await cq.message.edit_text(f"🗑 <b>{html.escape(code)}</b> promocode o'chirildi.", reply_markup=kb)
            except Exception:
                return await send(f"🗑 <b>{html.escape(code)}</b> promocode o'chirildi.", reply_markup=kb)
        if sub == "promo_new" and has_rank(uid, "kichik"):
            items_list = list(SHOP_ITEMS.items())
            rows = [[b("💵 So'm berish", "ap:promo_som", style="success")]]
            for i in range(0, len(items_list), 2):
                pair = items_list[i:i + 2]
                rows.append([b(lbl, f"ap:promo_i:{code}", style="primary") for code, (lbl, _) in pair])
            rows.append([b("✍️ Boshqa narsa (qo'lda yozish)", "ap:promo_custom", style="primary")])
            rows.append([b("⬅️ Admin Panel", "apanel_open")])
            return await send("Promocode uchun sovg'ani tanlang yoki o'zingiz yozing:", reply_markup=Markup(inline_keyboard=rows))
        if sub == "promo_som" and has_rank(uid, "kichik"):
            states[uid] = ("ap_promo_som_amt", None)
            return await send("💵 Necha so'm berilsin? (masalan: 5000)")
        if sub == "promo_custom" and has_rank(uid, "kichik"):
            states[uid] = ("ap_promo_custom_item", None)
            return await send("Bermoqchi bo'lgan sovg'ani yozing:")
        if sub == "promo_i" and has_rank(uid, "kichik"):
            item_name = SHOP_ITEMS[parts[2]][0]
            states[uid] = ("ap_promo_new", item_name)
            return await send(f"Sovg'a: <b>{item_name}</b>\nYuboring: <code>KOD limit</code> (masalan: GIFT10 5)")
        if sub == "top" and has_rank(uid, "kichik"):
            lim = int(parts[2])
            return await send(await top_text(lim), reply_markup=apanel_kb(rank), disable_web_page_preview=True)
        if sub == "anons" and has_rank(uid, "kichik"):
            states[uid] = ("ap_anons", None)
            return await send("📣 Anons xabarini yuboring:")
        if sub == "chat_anons" and has_rank(uid, "kotta"):
            states[uid] = ("ap_chat_anons", None)
            return await send("📢 Barcha kanal va guruhlarga yuboriladigan anons xabarini yuboring (/cancel — bekor):")
        if sub == "gates" and has_rank(uid, "orta"):
            return await render_gates_panel(send)
        if sub == "gadd" and has_rank(uid, "orta"):
            states[uid] = ("ap_gate_add", None)
            return await send("Majburiy kanal @username yoki zayavka havolasini (https://t.me/+...) yuboring:")
        if sub == "gtoggle" and has_rank(uid, "orta"):
            cid = int(parts[2])
            q("UPDATE bot_gates SET active=1-active WHERE chat_id=?", cid)
            return await render_gates_panel(send)
        if sub == "gdel" and has_rank(uid, "orta"):
            q("DELETE FROM bot_gates WHERE chat_id=?", int(parts[2]))
            return await render_gates_panel(send)
        if sub == "contests" and has_rank(uid, "orta"):
            rows = [[b(f"🏁 #{c['id']} ({c['kind']})", f"ap:cend:{c['id']}")]
                    for c in many("SELECT * FROM contests WHERE active=1 ORDER BY id DESC LIMIT 15")]
            rows.append([b("⬅️ Admin Panel", "apanel_open")])
            return await send("Faol konkurslar:", reply_markup=Markup(inline_keyboard=rows))
        if sub == "cend" and has_rank(uid, "orta"):
            await finish(bot, int(parts[2]))
            return await send("Yakunlandi ✅", reply_markup=apanel_kb(rank))
        if sub == "admins" and has_rank(uid, "kotta"):
            rows = [f"• <code>{a['user_id']}</code> — <b>{a['rank']}</b>" for a in many("SELECT * FROM bot_admins")]
            kb = [[b("➕ Admin qo'shish", "ap:aadd", style="success")], [b("⬅️ Admin Panel", "apanel_open")]]
            return await send("👮 <b>Adminlar:</b>\n" + ("\n".join(rows) or "Yo'q"), reply_markup=Markup(inline_keyboard=kb))
        if sub == "aadd" and has_rank(uid, "kotta"):
            states[uid] = ("ap_admin_add", None)
            return await send("Yuboring: <code>user_id kichik|orta|kotta</code>")
        if sub == "user" and has_rank(uid, "kotta"):
            states[uid] = ("ap_user_ban", None)
            return await send("Yuboring: <code>user_id 1</code> (ban) yoki <code>user_id 0</code> (unban)")
        if sub == "backup" and has_rank(uid, "kotta"):
            data_bytes = DB_PATH.read_bytes()
            await send(f"💾 Zaxira ({len(data_bytes)} bayt)")
            return await cq.message.answer_document(BufferedInputFile(data_bytes, "data_backup.db"))
        return await send("⛔ Sizning rank yetarli emas.", reply_markup=apanel_kb(rank))

    if data.startswith("new:"):
        states[uid] = ("channel", data[4:])
        rows = [[b(ch["title"], f"ch:{data[4:]}:{ch['id']}")] for ch in await my_channels(bot, uid)]
        return await send(ASK_CHANNEL, reply_markup=back(*rows, add_bot()))

    if data.startswith("ch:"):
        _, kind, chat = data.split(":")
        if await is_admin(bot, int(chat), uid):
            await ask_next(cq.message, uid, kind, int(chat))
        return

    if data == "link":
        u = one("SELECT balance, ref_count FROM users WHERE id=?", uid)
        bal = u["balance"] if u else 0
        rc = u["ref_count"] if u else 0
        text = (
            f"👤 <b>Profilingiz</b>\n"
            f"💰 Balans: <b>{bal} so'm</b>\n"
            f"👥 Referallar: <b>{rc} ta</b> (+{REF_BONUS} so'm tasdiqlangan obunadan)\n\n"
            f"🔗 Referal havolangiz:\nhttps://t.me/{BOT_NAME}?start=ref_{uid}"
        )
        return await send(text, reply_markup=back([b("🔄 Yangilash", "link")]), disable_web_page_preview=True)

    if data == "help":
        return await send(HELP, reply_markup=back())

    if data == "stats":
        return await send(f"{stats_text()}\n📣 Kanallar: {count('channels')}", reply_markup=back())

    ids = [ch["id"] for ch in await my_channels(bot, uid)]
    mine = many(f"SELECT * FROM contests WHERE chat IN ({','.join('?' * len(ids))}) ORDER BY id DESC", *ids) if ids else []

    if data in ("endnft", "settings") and not ids:
        return await send("❌ Bot admin bo'lgan kanal topilmadi.", reply_markup=back(add_bot()))

    if data.startswith("my:") or data == "endnft":
        kind = "nft" if data == "endnft" else data[3:]
        items = [c for c in mine if c["kind"] == kind and c["active"]][:20]
        if not items:
            return await send(EMPTY[kind], reply_markup=back())
        rows = [[b(f"🏁 #{c['id']} tugatish", f"end:{c['id']}", style="danger")] for c in items]
        return await send("Faol konkurslar:", reply_markup=back(*rows))

    if data.startswith("end:"):
        cid = int(data[4:])
        if any(c["id"] == cid and c["active"] for c in mine):
            await finish(bot, cid)
            return await send("Yakunlandi 🏁", reply_markup=menu(uid))

    if data.split(":")[0] in ("sub", "del", "add", "panel"):
        parts = data.split(":")
        chat = int(parts[1])
        if chat not in ids:
            return await send("Admin emassiz.")
        if parts[0] == "add":
            states[uid] = ("sponsor", chat)
            return await send("Majburiy kanal @nomini yoki zayavka havolasini yuboring:")
        if parts[0] == "sub":
            q("UPDATE channels SET need_sub=1-need_sub WHERE id=?", chat)
        if parts[0] == "del":
            q("DELETE FROM sponsors WHERE chat=? AND sponsor=?", chat, int(parts[2]))
        return await panel(cq.message, bot, chat)

    if data == "settings":
        rows = [[b(c["title"], f"panel:{c['id']}")] for c in await my_channels(bot, uid)]
        return await send("Kanalni tanlang:", reply_markup=Markup(inline_keyboard=rows))


@dp.chat_member()
async def member_left(event):
    new = event.new_chat_member
    chat, uid = event.chat.id, new.user.id
    q("DELETE FROM join_requests WHERE chat=? AND user=?", chat, uid)
    gone = new.status in ("left", "kicked") or (new.status == "restricted" and not new.is_member)
    if one("SELECT 1 FROM bot_gates WHERE chat_id=? AND active=1", chat):
        if gone:
            await revoke_referral(event.bot, uid)
        else:
            await claim_referral_if_ready(event.bot, uid)
    if not gone:
        return
    ch = one("SELECT need_sub FROM channels WHERE id=?", chat)
    if not ch or not ch["need_sub"]:
        return
    for c in many("SELECT c.id FROM contests c JOIN votes v ON v.contest=c.id WHERE c.chat=? AND c.active=1 AND v.voter=?", chat, uid):
        voted = one("SELECT player FROM votes WHERE contest=? AND voter=?", c["id"], uid)
        q("DELETE FROM votes WHERE contest=? AND voter=?", c["id"], uid)
        if voted:
            await refresh_player_card(event.bot, voted["player"])
        await later(event.bot, c["id"])


def read_token():
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("BOT_TOKEN environment variable is not set.")
    return token


async def start_health_server():
    app = web.Application()
    app.router.add_get("/", lambda req: web.Response(text="Bot ishlayapti!"))
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "8080"))).start()


async def timer(bot):
    while True:
        now = int(time.time())
        for c in many("SELECT id FROM contests WHERE active=1 AND ends>0 AND ends<=?", now):
            try:
                await finish(bot, c["id"])
            except Exception as e:
                print("Tugatishda xato:", e)
        q("DELETE FROM shop_discounts WHERE expires>0 AND expires<=?", now)
        await asyncio.sleep(20)


backed_up = None
last_backup_msg = 0


async def backup(bot):
    global backed_up, last_backup_msg
    changes = db.total_changes
    if not BACKUP_CHAT or changes == backed_up:
        return
    try:
        msg = await bot.send_document(BACKUP_CHAT, BufferedInputFile(DB_PATH.read_bytes(), "data.db"),
                                      disable_notification=True)
        await bot.pin_chat_message(BACKUP_CHAT, msg.message_id, disable_notification=True)
        old, last_backup_msg = last_backup_msg, msg.message_id
        backed_up = changes
        if old:
            await bot.delete_message(BACKUP_CHAT, old)
    except Exception as e:
        print("Zaxira xatosi:", e)


async def backup_loop(bot):
    while True:
        await asyncio.sleep(120)
        await backup(bot)


async def main():
    global BOT_NAME
    bot = Bot(read_token(), default=DefaultBotProperties(parse_mode="HTML"))
    bot.session.middleware(lang_middleware)
    await bot.set_my_commands(commands("uz"))
    BOT_NAME = (await bot.get_me()).username
    print(f"Bot ishlayapti: @{BOT_NAME}")
    await start_health_server()
    asyncio.create_task(timer(bot))
    await backup(bot)
    saver = asyncio.create_task(backup_loop(bot))
    await dp.start_polling(
        bot,
        allowed_updates=[
            "message", "channel_post", "chat_join_request", "callback_query", "chat_member", "my_chat_member",
            "message_reaction", "message_reaction_count", "pre_checkout_query"
        ],
        close_bot_session=False
    )
    # to'xtashdan oldin oxirgi zaxira
    saver.cancel()
    await backup(bot)
    await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
