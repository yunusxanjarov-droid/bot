import asyncio, html, os, random, sqlite3, time
from pathlib import Path

from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command, CommandStart, CommandObject
from aiogram.types import (
    BufferedInputFile, Message, CallbackQuery, MessageReactionUpdated,
    InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup
)

BASE = Path(__file__).parent
db = sqlite3.connect(BASE / "data.db")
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
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT, ref INTEGER);
""")

for col in (
    "prize TEXT DEFAULT ''",
    "ends INTEGER DEFAULT 0",
    "rules TEXT DEFAULT ''",
    "started INTEGER DEFAULT 0",
):
    try:
        db.execute("ALTER TABLE contests ADD COLUMN " + col)
    except sqlite3.OperationalError:
        pass

for col in (
    "username TEXT DEFAULT ''",
    "post_msg INTEGER DEFAULT 0",
    "reactions INTEGER DEFAULT 0",
    "stars INTEGER DEFAULT 0",
    "comments INTEGER DEFAULT 0",
    "attempt INTEGER DEFAULT 1",
):
    try:
        db.execute("ALTER TABLE players ADD COLUMN " + col)
    except sqlite3.OperationalError:
        pass

dp = Dispatcher()
pending = set()
pending_players = set()
states = {}
BOT_NAME = ""
TITLES = {"nft": "💎 NFT BATTLE", "vote": "🙋 OVOZLI BATTLE", "random": "🎁 RANDOM KONKURS"}
MAX_PLAYERS = 50
OWNER = "@Xanjarovvv707"
ADMINS = "@Xanjarovvv707, @Crypto_saIIer"

# Ball va cheklovlar
REACTION_PTS = 1
COMMENT_PTS = 3
STAR_PTS = 5

MAX_REACTIONS = 300
MAX_COMMENTS = 300
# Stars — VIP (cheklovsiz)

MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


def q(sql, *args):
    cur = db.execute(sql, args)
    db.commit()
    return cur


def one(sql, *args):
    return db.execute(sql, args).fetchone()


def many(sql, *args):
    return db.execute(sql, args).fetchall()


def b(text, data=None, url=None, style=None):
    return Btn(text=text, callback_data=data, url=url, style=style)


def menu():
    return Markup(inline_keyboard=[
        [b("💎 NFT battle yaratish", "new:nft", style="primary"), b("📂 Mening NFT battlelarim", "my:nft")],
        [b("🙋 Battle yaratish", "new:vote", style="primary"), b("📋 Mening ovoz battlelarim", "my:vote")],
        [b("➕ Konkurs yaratish", "new:random", style="primary"), b("🔮 Mening konkurslarim", "my:random")],
        [b("⚙️ Sozlamalar", "settings"), b("➕ Ball qo'shish", "points")],
        [b("🏁 NFT battleni tugatish", "endnft", style="danger")],
        [b("🔗 Mening havolam", "link"), b("📊 Statistika", "stats")],
        [b("ℹ️ Yordam", "help")],
    ])


WELCOME = ("🔥 <b>NFT Battle o'tkazmoqchimisiz?</b>\n\n"
           "Bot orqali kanalingizda NFT battle, ovozli battle yoki random konkurs o'tkazing.\n\n"
           "📌 Botni kanalingizga admin qiling va tugmani tanlang.\n\n"
           "👮 Boshqarish faqat kanal adminlari uchun.\n\n🚀 Sinab ko'ring!")

BACK = "⬅️ Orqaga"


def back(*rows):
    return Markup(inline_keyboard=[*rows, [b(BACK, "back")]])


def add_bot():
    return [b("➕ Botni kanalga qo'shish", style="success",
              url=f"https://t.me/{BOT_NAME}?startchannel&admin=post_messages+edit_messages+delete_messages+invite_users")]


ASK_CHANNEL = ("📣 <i>Battle o'tkazmoqchi bo'lgan kanalingiz havolasini yuboring</i>\n\n"
               "• @kanal_nomi yoki https://t.me/kanal_nomi\n"
               "• Yopiq kanal bo'lsa — kanaldan bitta postni shu yerga forward qiling.\n\n"
               "⚠️ Bot o'sha kanalda admin bo'lishi kerak, siz ham kanal admini bo'lishingiz kerak.\n\n"
               "❌ Bekor: /cancel")

EMPTY = {"nft": "📂 Sizda faol NFT battle yo'q.\n\n💎 «NFT battle yaratish» tugmasi orqali yarating.",
         "vote": "Sizda hali ovozli battle yo'q.\n\n🙋 «Battle yaratish» tugmasi orqali yarating.",
         "random": "🔮 Sizda hali konkurs yo'q.\n\n➕ «Konkurs yaratish» tugmasi orqali yarating."}

HELP = ("ℹ️ <b>Yordam</b>\n\n"
        "1️⃣ Botni kanalingizga admin qiling (post yozish, tahrirlash huquqi bilan).\n"
        "2️⃣ Menyudan kerakli bo'limni tanlang:\n"
        f"💎 NFT battle — Reaksiya ({REACTION_PTS} ball, limit {MAX_REACTIONS}), "
        f"Komment ({COMMENT_PTS} ball, limit {MAX_COMMENTS}), "
        f"Stars ({STAR_PTS} ball, VIP cheklovsiz).\n"
        "🙋 Battle — «Qatnashish» va tugmali ovoz berish.\n"
        "➕ Konkurs — tasodifiy g'olib.\n"
        "3️⃣ ⚙️ Sozlamalar — majburiy kanallar.\n\n"
        "<b>Buyruqlar:</b> /tugat /top /export /ochir /qayta /homiy /cancel\n\n"
        f"👑 Adminlar: {ADMINS}\n🐞 Xatolar haqida egasiga yozing: {OWNER}")


def count(sql, *args):
    return one("SELECT COUNT(*) FROM " + sql, *args)[0]


def player_score_expr():
    return (
        f"p.bonus + (MIN(p.reactions, {MAX_REACTIONS}) * {REACTION_PTS}) "
        f"+ (p.stars * {STAR_PTS}) "
        f"+ (MIN(p.comments, {MAX_COMMENTS}) * {COMMENT_PTS}) "
        f"+ (SELECT COUNT(*) FROM votes v WHERE v.player=p.id)"
    )


def profile(user):
    uid = user.id
    best = max([p["score"] for r in many("SELECT contest FROM players WHERE user=?", uid)
                for p in players(r["contest"]) if p["user"] == uid], default=0)
    return (f"👋 Salom, {html.escape(user.first_name)}!\n\n🤖 NFT Konkurs Boti\n\n"
            f"👥 Referallaringiz: {count('users WHERE ref=?', uid)}\n🙋 Eng yuqori ballingiz: {best}\n\n"
            f"🔗 Havolangiz:\nhttps://t.me/{BOT_NAME}?start=ref_{uid}\n\n"
            f"👑 Adminlar: {ADMINS}")


async def is_admin(bot, chat, user):
    try:
        m = await bot.get_chat_member(chat, user)
        return m.status in ("creator", "administrator")
    except Exception:
        return False


def players(cid):
    return many(f"""SELECT p.*, {player_score_expr()} AS score
                    FROM players p WHERE contest=? ORDER BY score DESC, p.id""", cid)


def prize_list(prize_text):
    return [line.strip() for line in (prize_text or "").splitlines() if line.strip()]


def medal(i):
    return MEDALS.get(i, f"{i}.")


def when(ts):
    return time.strftime("%d.%m.%Y %H:%M", time.localtime(ts))


def participant_card_text(p):
    uname = f" (@{p['username']})" if p["username"] else ""
    r_cnt = min(p["reactions"], MAX_REACTIONS)
    c_cnt = min(p["comments"], MAX_COMMENTS)
    r_pts = r_cnt * REACTION_PTS
    s_pts = p["stars"] * STAR_PTS
    c_pts = c_cnt * COMMENT_PTS
    total = p["bonus"] + r_pts + s_pts + c_pts
    return (
        f"👤 Ishtirokchi: {html.escape(p['name'])}{html.escape(uname)} ({p['attempt']}-marta)\n\n"
        f"👍 Reaksiyalar: {r_cnt}/{MAX_REACTIONS} ({r_pts} ball)\n"
        f"💬 Kommentlar: {c_cnt}/{MAX_COMMENTS} ({c_pts} ball)\n"
        f"⭐ Stars (VIP): {p['stars']} ({s_pts} ball)\n\n"
        f"📊 Jami: <b>{total} ball</b>"
    )


def participant_card_kb(pid, active=True):
    if not active:
        return None
    return Markup(inline_keyboard=[
        [b(f"👍 Reaksiya (+{REACTION_PTS})", f"rbtn:{pid}"), b(f"⭐ Stars (+{STAR_PTS})", f"sbtn:{pid}")],
        [b(f"💬 Komment (+{COMMENT_PTS})", f"cbtn:{pid}")],
    ])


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
        lines.append(f"🕔 Tugash vaqti: {when(c['ends'])}")
    if c["rules"]:
        lines.append(f"\n{html.escape(c['rules'])}")

    quote_body = "\n".join(lines)
    text = (
        f"🚀 <b>Like konkursga start berildi</b>\n\n"
        f"<blockquote>{quote_body}</blockquote>\n\n"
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
    if c["kind"] == "nft":
        return nft_post(c, len(ps))
    text = f"<b>{TITLES[c['kind']]} #{cid}</b>\n\nIshtirokchilar: {len(ps)}"
    if c["prize"]:
        text += f"\n🎁 Sovrin: {html.escape(c['prize'])}"
    if c["active"] and c["ends"]:
        text += f"\n⏰ Tugaydi: {time.strftime('%d.%m %H:%M', time.localtime(c['ends']))}"
    rows = []
    if c["kind"] == "random":
        text += f"\nG'oliblar soni: {c['winners']}"
    else:
        for i, p in enumerate(ps, 1):
            name = html.escape(p["name"])
            if p["link"]:
                name = f'<a href="{html.escape(p["link"])}">{name}</a>'
            text += f"\n{i}. {name} — {p['score']}"
            if c["active"]:
                rows.append([b(f"❤️ {p['name']} — {p['score']}", f"vote:{p['id']}")])
    if c["active"]:
        rows.append([b("✅ Ishtirok etish", url=f"https://t.me/{BOT_NAME}?start=join_{cid}", style="success")])
    else:
        text += "\n\n🏁 <b>Tugadi</b>"
    return text, Markup(inline_keyboard=rows)


async def results(m, c):
    ps = players(c["id"])
    prizes = prize_list(c["prize"])
    lines, rows = [f"📊 <b>Battle #{c['id']} natijalari</b>"], []
    for i, p in enumerate(ps, 1):
        name = html.escape(p["name"])
        pr = f" — 🎁 {html.escape(prizes[i - 1])}" if i <= len(prizes) else ""
        lines.append(f"{medal(i)} {name} — <b>{p['score']}</b> ball{pr}")
        if c["active"] and c["kind"] != "nft":
            rows.append([b(f"❤️ {p['name']} — {p['score']}", f"vote:{p['id']}")])
    if not ps:
        lines.append("Hali ishtirokchi yo'q.")
    await m.answer("\n".join(lines), reply_markup=Markup(inline_keyboard=rows),
                   disable_web_page_preview=True)


async def panel(m, bot, chat):
    ch = one("SELECT * FROM channels WHERE id=?", chat)
    rows = [[b(f"{'✅' if ch['need_sub'] else '❌'} O'z kanaliga obuna shart", f"sub:{chat}")]]
    for r in many("SELECT * FROM sponsors WHERE chat=?", chat):
        rows.append([b(f"🗑 {r['username']} ni olib tashlash", f"del:{chat}:{r['sponsor']}", style="danger")])
    rows.append([b("➕ Majburiy kanal qo'shish", f"add:{chat}", style="success")])
    await m.answer(f"⚙️ <b>Admin panel: {html.escape(ch['title'])}</b>\n"
                   "Qatnashish va ovoz berish uchun kerakli obunalar:",
                   reply_markup=Markup(inline_keyboard=rows))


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
    states[m.from_user.id] = ("ball", cid)
    await results(m, c)
    await m.answer("Yozing: o'rin tur soni\n"
                   f"Masalan: 1 s 2 (2 ta stars = +{2 * STAR_PTS} ball, cheklovsiz)\n"
                   f"yoki: 1 r 3 (3 ta reaksiya = +{3 * REACTION_PTS} ball, limit {MAX_REACTIONS})\n"
                   f"yoki: 1 k 5 (5 ta komment = +{5 * COMMENT_PTS} ball, limit {MAX_COMMENTS})\n"
                   "Yoki oddiy: 1 10 (+10 bonus ball)")


async def refresh(bot, cid):
    c = one("SELECT * FROM contests WHERE id=?", cid)
    if not c:
        return
    text, kb = post(cid)
    try:
        await bot.edit_message_text(text, chat_id=c["chat"], message_id=c["msg"], reply_markup=kb,
                                    disable_web_page_preview=c["kind"] != "nft")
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
        await bot.edit_message_text(
            participant_card_text(p),
            chat_id=c["chat"],
            message_id=p["post_msg"],
            reply_markup=participant_card_kb(pid, bool(c["active"]))
        )
    except Exception:
        pass


async def later(bot, cid):
    if cid in pending:
        return
    pending.add(cid)
    await asyncio.sleep(2)
    pending.discard(cid)
    await refresh(bot, cid)


async def later_player(bot, pid):
    if pid in pending_players:
        return
    pending_players.add(pid)
    await asyncio.sleep(1.5)
    pending_players.discard(pid)
    await refresh_player_card(bot, pid)


async def create(bot, kind, chat, owner, winners=1, prize="", hours=0, rules=""):
    cid = q("INSERT INTO contests(kind,chat,owner,winners,prize,ends) VALUES(?,?,?,?,?,?)",
            kind, chat, owner, winners, prize, int(time.time() + hours * 3600) if hours else 0).lastrowid
    q("UPDATE contests SET rules=?, started=? WHERE id=?", rules, int(time.time()), cid)
    text, kb = post(cid)
    try:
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
        if c["kind"] == "random":
            win = random.SystemRandom().sample(ps, min(c["winners"], len(ps)))
        else:
            win = ps[:max(c["winners"], len(prizes), 1)]
        lines = []
        for i, p in enumerate(win, 1):
            pr = f" — 🎁 {html.escape(prizes[i - 1])}" if i <= len(prizes) else ""
            lines.append(
                f"{medal(i)} <a href=\"tg://user?id={p['user']}\">{html.escape(p['name'])}</a> "
                f"({p['score']} ball){pr}"
            )
        result = "🏆 <b>G'oliblar:</b>\n" + "\n".join(lines)
    await refresh(bot, cid)
    await bot.send_message(c["chat"], f"<b>{TITLES[c['kind']]} #{cid} yakunlandi!</b>\n\n{result}")


@dp.message(CommandStart(), F.chat.type == "private")
async def start(m: Message, command: CommandObject):
    states.pop(m.from_user.id, None)
    arg = command.args or ""
    ref = int(arg[4:]) if arg.startswith("ref_") and arg[4:].isdigit() and len(arg) < 20 else None
    q("INSERT OR IGNORE INTO users VALUES(?,?,?)", m.from_user.id, m.from_user.full_name[:30],
      ref if ref != m.from_user.id else None)
    if arg == "cap":
        return await captcha(m)
    action, _, num = arg.partition("_")
    if action in ("res", "end", "set", "ball") and num.isdigit():
        return await deep_link(m, action, int(num))
    if arg.startswith("join_") and arg[5:].isdigit():
        return await join(m, int(arg[5:]))
    await m.answer(WELCOME, reply_markup=menu())


async def subscribed(bot, chat, user):
    ch = one("SELECT need_sub FROM channels WHERE id=?", chat)
    need = [chat] if not ch or ch["need_sub"] else []
    need += [r["sponsor"] for r in many("SELECT sponsor FROM sponsors WHERE chat=?", chat)]
    for target in need:
        try:
            if (await bot.get_chat_member(target, user)).status in ("left", "kicked"):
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
        return await m.answer("Avval kanal va homiylarga obuna bo'ling, keyin qayta bosing."
                              + sponsor_text(c["chat"]))
    if one("SELECT 1 FROM players WHERE contest=? AND user=?", cid, m.from_user.id):
        return await m.answer("Siz allaqachon qatnashyapsiz ✅")
    if c["kind"] != "random" and len(players(cid)) >= MAX_PLAYERS:
        return await m.answer("Joylar to'ldi.")

    uname = m.from_user.username or ""
    attempt = count("players WHERE user=?", m.from_user.id) + 1
    pid = q(
        "INSERT INTO players(contest,user,name,username,attempt) VALUES(?,?,?,?,?)",
        cid, m.from_user.id, m.from_user.full_name[:30], uname, attempt
    ).lastrowid

    if c["kind"] == "nft":
        p = one("SELECT * FROM players WHERE id=?", pid)
        try:
            pmsg = await m.bot.send_message(
                c["chat"],
                participant_card_text(p),
                reply_markup=participant_card_kb(pid, True)
            )
            q("UPDATE players SET post_msg=? WHERE id=?", pmsg.message_id, pid)
        except Exception:
            pass

    await refresh(m.bot, cid)
    await m.answer(
        "✅ Tabriklaymiz, siz konkursga qo'shildingiz!\n"
        "Kanalda sizning shaxsiy ovoz yig'ish postingiz chiqdi.\n"
        f"👍 Reaksiya: {REACTION_PTS} ball (limit {MAX_REACTIONS})\n"
        f"💬 Komment: {COMMENT_PTS} ball (limit {MAX_COMMENTS})\n"
        f"⭐ Stars (VIP): {STAR_PTS} ball (cheklovsiz)"
    )


@dp.message(Command("bekor", "cancel"), F.chat.type == "private")
async def cancel(m: Message):
    states.pop(m.from_user.id, None)
    await m.answer("Bekor qilindi.", reply_markup=menu())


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


# Kanalda postga reaksiya qo'yilganda avtomatik ball (limit: MAX_REACTIONS = 300)
@dp.message_reaction()
async def on_reaction(event: MessageReactionUpdated):
    p = one("SELECT p.id, p.contest, p.reactions FROM players p JOIN contests c ON c.id=p.contest "
            "WHERE c.chat=? AND p.post_msg=? AND c.active=1",
            event.chat.id, event.message_id)
    if not p:
        return
    old_c = len(event.old_reaction or [])
    new_c = len(event.new_reaction or [])
    diff = new_c - old_c
    if diff == 0:
        return
    new_val = max(0, min(MAX_REACTIONS, p["reactions"] + diff))
    if new_val == p["reactions"]:
        return
    q("UPDATE players SET reactions=? WHERE id=?", new_val, p["id"])
    await later_player(event.bot, p["id"])
    await later(event.bot, p["contest"])


# Kanalga ulangan komment guruhida izoh yozilganda avtomatik +3 ball
# Qat'iy cheklov: bitta odam butun konkursda faqat 1 marta va faqat 1 ta ishtirokchiga komment yoza oladi!
@dp.message(F.chat.type.in_({"group", "supergroup"}), F.reply_to_message)
async def on_comment(m: Message):
    if not m.from_user:
        return
    rep = m.reply_to_message
    if not rep or not rep.forward_from_chat or not rep.forward_from_message_id:
        return
    p = one("SELECT p.id, p.contest, p.comments FROM players p JOIN contests c ON c.id=p.contest "
            "WHERE c.chat=? AND p.post_msg=? AND c.active=1",
            rep.forward_from_chat.id, rep.forward_from_message_id)
    if not p:
        return
    if p["comments"] >= MAX_COMMENTS:
        return
    try:
        q("INSERT INTO comment_votes(contest,voter,player) VALUES(?,?,?)",
          p["contest"], m.from_user.id, p["id"])
    except sqlite3.IntegrityError:
        return
    q("UPDATE players SET comments=MIN(?, comments+1) WHERE id=?", MAX_COMMENTS, p["id"])
    await later_player(m.bot, p["id"])
    await later(m.bot, p["contest"])


# Karta ostidagi tugmalar (ma'lumot / admin ball qo'shish)
@dp.callback_query(F.data.startswith(("rbtn:", "sbtn:", "cbtn:")))
async def card_buttons(cq: CallbackQuery):
    kind, pid = cq.data.split(":")
    pid = int(pid)
    p = one("SELECT * FROM players WHERE id=?", pid)
    c = p and one("SELECT * FROM contests WHERE id=? AND active=1", p["contest"])
    if not c:
        return await cq.answer("Battle tugagan.", show_alert=True)
    if await is_admin(cq.bot, c["chat"], cq.from_user.id):
        if kind == "rbtn":
            if p["reactions"] >= MAX_REACTIONS:
                return await cq.answer(f"Reaksiya limiti to'ldi ({MAX_REACTIONS}).", show_alert=True)
            q("UPDATE players SET reactions=MIN(?, reactions+1) WHERE id=?", MAX_REACTIONS, pid)
        elif kind == "cbtn":
            if p["comments"] >= MAX_COMMENTS:
                return await cq.answer(f"Komment limiti to'ldi ({MAX_COMMENTS}).", show_alert=True)
            q("UPDATE players SET comments=MIN(?, comments+1) WHERE id=?", MAX_COMMENTS, pid)
        else:
            q("UPDATE players SET stars=stars+1 WHERE id=?", pid)
        await cq.answer("Qo'shildi ✅ (admin)")
        await later_player(cq.bot, pid)
        await later(cq.bot, c["id"])
    else:
        tips = {
            "rbtn": f"Postga 👍 reaksiya bosing (+{REACTION_PTS} ball, limit {MAX_REACTIONS})!",
            "sbtn": f"Stars yuboring (+{STAR_PTS} ball, VIP cheklovsiz)!",
            "cbtn": f"Post ostida 1 marta komment qoldiring (+{COMMENT_PTS} ball, limit {MAX_COMMENTS})!",
        }
        await cq.answer(tips[kind], show_alert=True)


async def admin_contest(m, args):
    if not args or not args[0].isdigit():
        await m.answer("Konkurs raqamini yozing. Masalan: /top 5")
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
        lines = [f"{i}. {html.escape(p['name'])} — {p['score']}" for i, p in enumerate(ps[:20], 1)]
        return await m.answer("\n".join(lines) or "Ishtirokchi yo'q.")
    if cmd == "export":
        rows = ["orin;ism;telegram_id;reaksiya;stars;komment;jami_ball"]
        for i, p in enumerate(ps, 1):
            name = p["name"].replace(";", " ").replace("\n", " ")
            if name.startswith(("=", "+", "-", "@")):
                name = "'" + name
            rows.append(f"{i};{name};{p['user']};{min(p['reactions'], MAX_REACTIONS)};{p['stars']};{min(p['comments'], MAX_COMMENTS)};{p['score']}")
        data = "\n".join(rows).encode("utf-8-sig")
        return await m.answer_document(BufferedInputFile(data, f"konkurs_{c['id']}.csv"))
    if cmd == "ochir":
        if len(args) != 2 or not args[1].isdigit() or not 1 <= int(args[1]) <= len(ps) or not c["active"]:
            return await m.answer("Faol konkurs uchun: /ochir raqam o'rin")
        pid = ps[int(args[1]) - 1]["id"]
        q("DELETE FROM votes WHERE player=?", pid)
        q("DELETE FROM comment_votes WHERE player=?", pid)
        q("DELETE FROM players WHERE id=?", pid)
        await refresh(m.bot, c["id"])
        return await m.answer("Ishtirokchi o'chirildi.")
    if c["active"] or c["kind"] != "random" or not ps:
        return await m.answer("/qayta faqat tugagan random konkurs uchun.")
    win = random.SystemRandom().sample(ps, min(c["winners"], len(ps)))
    names = "\n".join(f'<a href="tg://user?id={p["user"]}">{html.escape(p["name"])}</a>' for p in win)
    await m.bot.send_message(c["chat"], f"🔁 <b>#{c['id']} qayta o'ynaldi. G'oliblar:</b>\n{names}")


@dp.message(Command("homiy"), F.chat.type == "private")
async def sponsor(m: Message, command: CommandObject):
    args = (command.args or "").split()
    if len(args) != 2 or not all(a.startswith("@") for a in args):
        return await m.answer("Format: /homiy @kanalim @homiy\nQayta yuborsangiz, homiy o'chadi.")
    try:
        main_ch, other = await m.bot.get_chat(args[0]), await m.bot.get_chat(args[1])
    except Exception:
        return await m.answer("Kanal topilmadi.")
    if not await is_admin(m.bot, main_ch.id, m.from_user.id):
        return await m.answer("Siz bu kanal admini emassiz.")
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
        return await m.answer("Topilmadi yoki siz admin emassiz.")
    await finish(m.bot, c["id"])
    await m.answer("Yakunlandi 🏁")


@dp.channel_post(F.text.lower() == "#nft")
async def hashtag(m: Message):
    q("INSERT OR IGNORE INTO channels(id,title) VALUES(?,?)", m.chat.id, m.chat.title)
    await create(m.bot, "nft", m.chat.id, 0)


async def ask_next(m, uid, kind, chat):
    data = {"kind": kind, "chat": chat}
    if kind in ("random", "nft"):
        states[uid] = ("winners", data)
        return await m.answer("Nechta o'rin (g'olib) bo'lsin? (Masalan: 5)")
    states[uid] = ("prize", data)
    await m.answer("Sovrin nima? (yo'q bo'lsa - yozing)")


@dp.message(F.chat.type == "private", F.text | F.forward_origin)
async def text_input(m: Message):
    uid = m.from_user.id
    if uid not in states:
        return await m.answer(WELCOME, reply_markup=menu())
    step, data = states[uid]
    t = (m.text or "").strip()

    if step == "channel":
        try:
            fwd = getattr(m.forward_origin, "chat", None)
            chat = await m.bot.get_chat(fwd.id if fwd else t if t.startswith("@") else "@" + t.rstrip("/").split("/")[-1])
            if chat.type != "channel":
                raise ValueError
        except Exception:
            return await m.answer("Kanal topilmadi. Botni admin qiling va @kanalnomi yuboring.")
        if not await is_admin(m.bot, chat.id, uid):
            return await m.answer("Siz bu kanal admini emassiz (yoki bot admin qilinmagan).")
        q("INSERT OR IGNORE INTO channels(id,title) VALUES(?,?)", chat.id, chat.title)
        return await ask_next(m, uid, data, chat.id)

    if step == "winners":
        if not t.isdigit() or not 1 <= int(t) <= 50:
            return await m.answer("1 dan 50 gacha son yozing.")
        n = int(t)
        if data["kind"] == "nft":
            states[uid] = ("nft_prize", {**data, "winners": n, "prizes": []})
            return await m.answer("1-o'ringa qanaqa sovg'a berilsin?\n"
                                  "(Masalan: t.me/nft/ViceCream-142454 yoki 💍 Uzuk gift)")
        states[uid] = ("prize", {**data, "winners": n})
        return await m.answer("Sovrin nima? (yo'q bo'lsa - yozing)")

    if step == "nft_prize":
        prizes = [*data["prizes"], t]
        if len(prizes) < data["winners"]:
            states[uid] = ("nft_prize", {**data, "prizes": prizes})
            return await m.answer(f"{len(prizes) + 1}-o'ringa qanaqa sovg'a berilsin?")
        states[uid] = ("rules", {**data, "prize": "\n".join(prizes)})
        return await m.answer("Qo'shimcha shartlar bo'lsa yozing. Yo'q bo'lsa: -")

    if step == "rules":
        if len(t) > 2000:
            return await m.answer("Juda uzun, 2000 belgigacha yozing.")
        states[uid] = ("hours", {**data, "rules": "" if t == "-" else t})
        return await m.answer("Necha soatdan keyin tugasin? (0 = qo'lda tugataman)")

    if step == "ball":
        parts = t.split()
        try:
            if len(parts) == 2:
                num, amount = int(parts[0]), int(parts[1])
                kind_b = "b"
            elif len(parts) == 3:
                num, kind_b, amount = int(parts[0]), parts[1].lower(), int(parts[2])
            else:
                raise ValueError
        except ValueError:
            return await m.answer("Masalan: 1 s 2 (1-o'ringa 2 stars) yoki 1 10 (+10 ball)")
        c = one("SELECT * FROM contests WHERE id=? AND active=1", data)
        ps = players(data)
        if not c or not await is_admin(m.bot, c["chat"], uid):
            return await m.answer("Mumkin emas.")
        if not 1 <= num <= len(ps) or abs(amount) > 1_000_000:
            return await m.answer("Bunday o'rin yo'q yoki ball juda katta.")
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
        await refresh(m.bot, data)
        return await m.answer("Ball qo'shildi ✅")

    if step == "sponsor":
        try:
            other = await m.bot.get_chat(t)
        except Exception:
            return await m.answer("Kanal topilmadi. @kanalnomi yuboring yoki /bekor.")
        me = await m.bot.me()
        if not t.startswith("@") or not await is_admin(m.bot, other.id, me.id):
            return await m.answer("Botni o'sha kanalga admin qiling va @kanalnomi yuboring.")
        if not await is_admin(m.bot, data, uid):
            return await m.answer("Mumkin emas.")
        q("INSERT OR IGNORE INTO sponsors VALUES(?,?,?)", data, other.id, t)
        states.pop(uid)
        return await panel(m, m.bot, data)

    if step == "prize":
        states[uid] = ("hours", {**data, "prize": "" if t == "-" else t[:200]})
        return await m.answer("Necha soatdan keyin tugasin? (0 = qo'lda tugataman)")

    if step == "hours":
        if not t.isdigit() or int(t) > 720:
            return await m.answer("0 dan 720 gacha son yozing.")
        states.pop(uid)
        if not await is_admin(m.bot, data["chat"], uid):
            return await m.answer("Siz admin emassiz.")
        try:
            create_data = {k: v for k, v in data.items() if k != "prizes"}
            cid = await create(m.bot, owner=uid, hours=int(t), **create_data)
        except Exception:
            return await m.answer("Post chiqmadi. Botga 'Post yozish' huquqini bering.")
        return await m.answer(f"Tayyor ✅ Kanalga joylandi (#{cid}).", reply_markup=menu())

    if step == "points":
        parts = t.split()
        try:
            cid, num, amount = map(int, parts)
        except ValueError:
            return await m.answer("Format: konkurs_raqami ishtirokchi_o'rni ball\nMasalan: 5 2 10")
        c = one("SELECT * FROM contests WHERE id=? AND active=1 AND kind!='random'", cid)
        if not c or not await is_admin(m.bot, c["chat"], uid):
            return await m.answer("Topilmadi yoki siz admin emassiz.")
        ps = players(cid)
        if not 1 <= num <= len(ps) or abs(amount) > 1_000_000:
            return await m.answer("Bunday o'rin yo'q yoki ball juda katta.")
        q("UPDATE players SET bonus=bonus+? WHERE id=?", amount, ps[num - 1]["id"])
        states.pop(uid)
        await refresh_player_card(m.bot, ps[num - 1]["id"])
        await refresh(m.bot, cid)
        return await m.answer("Ball qo'shildi ✅", reply_markup=menu())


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
    try:
        q("INSERT INTO votes VALUES(?,?,?)", c["id"], cq.from_user.id, p["id"])
    except sqlite3.IntegrityError:
        return await cq.answer("Siz allaqachon ovoz bergansiz.", show_alert=True)
    await cq.answer("Ovoz qabul qilindi ❤️")
    await later(cq.bot, c["id"])


async def my_channels(bot, uid):
    return [ch for ch in many("SELECT * FROM channels") if await is_admin(bot, ch["id"], uid)]


@dp.callback_query()
async def buttons(cq: CallbackQuery):
    uid, data, bot = cq.from_user.id, cq.data, cq.bot
    if cq.message.chat.type != "private":
        return await cq.answer()
    await cq.answer()
    send = cq.message.answer
    states.pop(uid, None)

    if data == "back":
        return await send(WELCOME, reply_markup=menu())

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
        kb = back([b("🔄 Yangilash", "link")])
        return await send(profile(cq.from_user), reply_markup=kb, disable_web_page_preview=True)

    if data == "help":
        return await send(HELP, reply_markup=back())

    if data == "top":
        rows = many("SELECT u.name, COUNT(*) n FROM users r JOIN users u ON u.id=r.ref "
                    "GROUP BY u.id ORDER BY n DESC LIMIT 10")
        text = "\n".join(f"{i}. {html.escape(r['name'])} — {r['n']}" for i, r in enumerate(rows, 1))
        return await send("🏆 <b>Top referallar</b>\n\n" + (text or "Hali yo'q."), reply_markup=back())

    ids = [ch["id"] for ch in await my_channels(bot, uid)]
    marks = ",".join("?" * len(ids))
    mine = many(f"SELECT * FROM contests WHERE chat IN ({marks}) ORDER BY id DESC", *ids) if ids else []

    if data in ("points", "endnft", "settings") and not ids:
        return await send("❌ Sizda bot admin bo'lgan kanal topilmadi.\n\n"
                          "Botni kanalingizga admin qilib qo'shing va NFT battle yarating.",
                          reply_markup=back(add_bot()))

    if data == "points":
        states[uid] = ("points", None)
        return await send("Yuboring: konkurs_raqami ishtirokchi_o'rni ball\nMasalan: 5 2 10")

    if data.startswith("my:") or data == "endnft":
        kind = "nft" if data == "endnft" else data[3:]
        items = [c for c in mine if c["kind"] == kind and c["active"]][:20]
        if not items:
            if data == "endnft":
                return await send("❌ Sizda faol NFT battle topilmadi.", reply_markup=back(add_bot()))
            return await send(EMPTY[kind], reply_markup=back())
        rows = [[b(f"🏁 #{c['id']} ni tugatish ({len(players(c['id']))} kishi)", f"end:{c['id']}",
                   style="danger")] for c in items]
        return await send("Faol konkurslar:", reply_markup=back(*rows))

    if data.startswith("end:"):
        cid = int(data[4:])
        if any(c["id"] == cid and c["active"] for c in mine):
            await finish(bot, cid)
            return await send("Yakunlandi 🏁", reply_markup=menu())
        return await send("Topilmadi.")

    if data.split(":")[0] in ("sub", "del", "add", "panel"):
        parts = data.split(":")
        chat = int(parts[1])
        if chat not in ids:
            return await send("Siz bu kanal admini emassiz.")
        if parts[0] == "add":
            states[uid] = ("sponsor", chat)
            return await send("Majburiy kanal @nomini yuboring (bot u yerda ham admin bo'lsin).")
        if parts[0] == "sub":
            q("UPDATE channels SET need_sub=1-need_sub WHERE id=?", chat)
        if parts[0] == "del":
            q("DELETE FROM sponsors WHERE chat=? AND sponsor=?", chat, int(parts[2]))
        return await panel(cq.message, bot, chat)

    if data == "settings":
        chs = await my_channels(bot, uid)
        if not chs:
            return await send("Hali kanal qo'shilmagan. Avval battle yarating.")
        rows = [[b(c["title"], f"panel:{c['id']}")] for c in chs]
        return await send("Qaysi kanalni sozlaymiz?", reply_markup=Markup(inline_keyboard=rows))

    if data == "stats":
        active = "contests WHERE active=1 AND kind=?"
        return await send(
            f"📊 <b>Bot statistikasi</b>\n\n👥 Foydalanuvchilar: {count('users')}\n"
            f"📣 Kanallar: {count('channels')}\n💎 Faol NFT battlelar: {count(active, 'nft')}\n"
            f"🙋 Faol ovozli battlelar: {count(active, 'vote')}\n🔮 Faol konkurslar: {count(active, 'random')}\n\n"
            f"🔗 Sizning referallaringiz: {count('users WHERE ref=?', uid)}",
            reply_markup=back([b("🙋 Top Reyting", "top")]))


@dp.chat_member()
async def member_left(event):
    if event.new_chat_member.status not in ("left", "kicked"):
        return
    chat, uid = event.chat.id, event.new_chat_member.user.id
    ch = one("SELECT need_sub FROM channels WHERE id=?", chat)
    if not ch or not ch["need_sub"]:
        return
    for c in many("SELECT c.id FROM contests c JOIN votes v ON v.contest=c.id "
                  "WHERE c.chat=? AND c.active=1 AND v.voter=?", chat, uid):
        q("DELETE FROM votes WHERE contest=? AND voter=?", c["id"], uid)
        await later(event.bot, c["id"])


def read_token():
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("BOT_TOKEN environment variable is not set.")
    return token


async def start_health_server():
    async def health(request):
        return web.Response(text="Bot ishlayapti!")

    app = web.Application()
    app.router.add_get("/", health)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", "8080"))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()


async def timer(bot):
    while True:
        for c in many("SELECT id FROM contests WHERE active=1 AND ends>0 AND ends<=?", int(time.time())):
            try:
                await finish(bot, c["id"])
            except Exception as e:
                print("Tugatishda xato:", e)
        await asyncio.sleep(20)


async def main():
    global BOT_NAME
    bot = Bot(read_token(), default=DefaultBotProperties(parse_mode="HTML"))
    BOT_NAME = (await bot.get_me()).username
    print(f"Bot ishlayapti: @{BOT_NAME}  (to'xtatish: Ctrl+C)")
    await start_health_server()
    asyncio.create_task(timer(bot))
    await dp.start_polling(
        bot,
        allowed_updates=["message", "channel_post", "callback_query", "chat_member", "message_reaction"]
    )


if __name__ == "__main__":
    asyncio.run(main())
