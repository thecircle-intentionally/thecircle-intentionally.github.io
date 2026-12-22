"""
Анкеты с сайта THE CIRCLE (22.12.2026).

Сайт отправляет заполненную анкету сюда (POST /api/form). Бот проверяет ответы теми же правилами, что и анкету
в Telegram, даёт номер TC-…, присылает карточку команде и пишет строку в таблицу.

Человек, который ещё не открыл бота, хранится под временным номером (WEB_BASE + n): Telegram не разрешает боту
писать первым. Когда он нажмёт на сайте «Выбрать время звонка в Telegram» (t.me/<бот>?start=web_…), анкета
привязывается к его настоящему Telegram, и дальше всё идёт как обычно.

Переменные Railway (необязательно):
  PORT         — порт (Railway задаёт сам)
  WEB_ORIGINS  — адреса сайта через запятую, если появится свой домен, например https://example.com

Отзывы с сайта: человек пишет отзыв в форме (POST /api/review), команде приходит карточка с текстом и ником.
Кнопка «Да, опубликовать» — и сайт сам показывает анонимный отзыв (GET /api/reviews отдаёт только текст и язык).
  /otzyvy        — все отзывы: ждут решения и уже на сайте
  /otzyv текст   — добавить отзыв, который человек прислал в личные сообщения (с его согласия)
  ответить (reply) на карточку отзыва новым текстом — исправить текст, например убрать имя
"""
import asyncio
import base64
import json
import logging
import os
import re
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from html import escape

from aiogram import F, Router
from aiogram.exceptions import TelegramForbiddenError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import BufferedInputFile, CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiohttp import web

import calls
import card
import sheets
from engine import next_question, validate
from storage import new_session

log = logging.getLogger("thecircle.web")
WEB_BASE = 4_000_000_000_000_000  # настоящих Telegram ID такого размера нет
LANGS = ("ru", "uk", "ro", "en")
MAX_PHOTOS, MAX_PHOTO_BYTES, MAX_BODY = 5, 4 * 1024 * 1024, 16 * 1024 * 1024
PER_HOUR = 6  # анкет с одного адреса в час
ORIGINS = {"https://thecirclero.com", "https://www.thecirclero.com", "https://thecircle-intentionally.github.io"} | {
    x.strip().rstrip("/") for x in os.getenv("WEB_ORIGINS", "").split(",") if x.strip()}
B = None  # модуль бота, задаётся в setup()
web_router = Router()
_hits: dict = defaultdict(deque)
_link_lock = asyncio.Lock()


def is_web(uid) -> bool:
    return isinstance(uid, int) and uid >= WEB_BASE


class BadForm(Exception):
    """Ошибка в анкете: код и вопрос, на котором она случилась."""
    def __init__(self, code: str, qid: str = ""):
        super().__init__(code)
        self.code, self.qid = code, qid


def _one(q, v):
    """Проверить один ответ так же, как это делает бот."""
    keys = {k for k, _ in q.options}
    if q.type == "choice":
        if isinstance(v, str) and v in keys:
            return v
        if q.allow_other and isinstance(v, str) and v.strip():
            return v.strip()[:300]
        raise BadForm("choose", q.id)
    if q.type == "multi":
        if not isinstance(v, list) or not v or len(v) > 25:
            raise BadForm("choose", q.id)
        out = []
        for x in v:
            x = str(x).strip()[:300]
            if x and (x in keys or q.allow_other) and x not in out:
                out.append(x)
        if not out or (q.max_select and len(out) > q.max_select):
            raise BadForm("choose", q.id)
        return out
    if q.type == "range":
        v = f"{v[0]}-{v[1]}" if isinstance(v, list) and len(v) == 2 else v
    return v


def check_answers(raw: dict) -> dict:
    """Собрать ответы в том же порядке и с теми же условиями, что в анкете бота."""
    if not isinstance(raw, dict):
        raise BadForm("empty")
    out, qid = {}, None
    while True:
        q = next_question(out, qid)
        if q is None:
            return out
        v = raw.get(q.id)
        if v in (None, "", [], "__skip__"):
            if not q.optional:
                raise BadForm("empty", q.id)
            out[q.id] = "__skip__"
        elif q.type in ("choice", "multi"):
            out[q.id] = _one(q, v)
        else:
            ok, val = validate(q, str(_one(q, v)), out)
            if not ok:
                raise BadForm(val, q.id)
            out[q.id] = val
        qid = q.id


def check_photos(raw) -> list[bytes]:
    if not isinstance(raw, list) or not raw:
        raise BadForm("photo")
    res = []
    for p in raw[:MAX_PHOTOS]:
        m = re.match(r"^data:image/(?:jpeg|png);base64,", str(p)[:40])
        if not m:
            raise BadForm("photo")
        try:
            data = base64.b64decode(p[m.end():], validate=True)
        except Exception:
            raise BadForm("photo")
        if len(data) > MAX_PHOTO_BYTES or not (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"):
            raise BadForm("photo")
        res.append(data)
    return res


async def upload_photos(bot, photos: list[bytes]) -> list[dict]:
    """Загрузить фото в Telegram через чат команды, чтобы получить их номера (само сообщение сразу удаляем)."""
    out = []
    for data in photos:
        for chat_id in B.ADMIN_IDS:
            try:
                m = await bot.send_photo(chat_id, BufferedInputFile(data, filename="photo.jpg"),
                                         disable_notification=True)
                out.append({"kind": "photo", "file_id": m.photo[-1].file_id})
                try:
                    await bot.delete_message(chat_id, m.message_id)
                except Exception:
                    pass
                break
            except Exception:
                log.exception("Не удалось загрузить фото с сайта")
    return out


def _db():
    B.db.db.execute("CREATE TABLE IF NOT EXISTS web_forms (n INTEGER PRIMARY KEY AUTOINCREMENT, token TEXT UNIQUE, "
                    "sub_id TEXT, created TEXT, linked INTEGER, pub INTEGER)")
    B.db.db.commit()
    return B.db.db


async def save_form(bot, data: dict) -> dict:
    lang = data.get("lang") if data.get("lang") in LANGS else "ru"
    if data.get("consent") is not True:
        raise BadForm("consent")
    raw = dict(data.get("answers") or {})
    answers = check_answers(raw)
    if answers.get("gender") == "m":
        if raw.get("men_terms") is not True:
            raise BadForm("men_terms")
        answers["men_terms"] = True
    photos = check_photos(data.get("photos"))
    files = await upload_photos(bot, photos)
    if not files:
        raise RuntimeError("photos not uploaded")
    now = datetime.now(timezone.utc)
    token, conn = secrets.token_urlsafe(16), _db()
    n = conn.execute("INSERT INTO web_forms (token, created, pub) VALUES (?,?,?)",
                     (token, now.isoformat(), int(data.get("pub") is True))).lastrowid
    conn.commit()
    uid = WEB_BASE + n
    came = str(answers.get("came_for") or "")
    rec = {"created": now.strftime("%Y-%m-%d %H:%M UTC"), "user_id": uid, "username": None, "lang": lang,
           "answers": answers, "photos": files, "photo_internal": True, "photo_public": False, "web": True,
           **({"src": came} if came.isdigit() else {})}
    sid = B.db.add_submission(uid, rec)
    conn.execute("UPDATE web_forms SET sub_id=? WHERE n=?", (sid, n))
    conn.commit()
    B.db.save(uid, {**new_session(), "stage": "done", "lang": lang, "answers": answers, "photos": files,
                    "photo_internal": True, "photo_public": False, "web": True, "consent_at": now.isoformat(),
                    "tg_name": answers.get("name")})
    asyncio.create_task(_after_save(bot, rec, bool(data.get("pub") is True), now))
    return {"ok": True, "id": sid, "link": f"https://t.me/{await B.bot_username(bot)}?start=web_{token}"}


async def _after_save(bot, rec: dict, pub: bool, now: datetime):
    """Карточка команде, таблица и запись о согласии — уже после ответа сайту."""
    try:
        await B._notify_admins(bot, f"🌐 <b>Анкета с сайта — {rec['id']}</b>\nБот ещё не открыт: пока человек не нажмёт "
                                    f"кнопку Telegram, пишите ему сами по контакту из карточки ниже.")
        await B.deliver(bot, rec)
    except Exception:
        log.exception("web deliver")
    try:
        lang = rec["lang"]
        await asyncio.to_thread(sheets.log_consent, [
            now.strftime("%Y-%m-%d %H:%M:%S UTC"), rec["id"], "", str(rec["answers"].get("name") or ""), lang,
            B._doc_ref("OFFER", lang), B._doc_ref("PRIVACY", lang),
            "анкета на сайте" + (" + согласие на анонимное видео/пост" if pub else "")])
    except Exception:
        log.exception("web consent")
    if pub:
        _pub_yes(rec["id"], rec["user_id"], now)


def _pub_yes(sid: str, uid: int, now: datetime):
    try:
        B._vc_init()
        B.db.db.execute("INSERT OR REPLACE INTO video_consent (sub_id, user_id, answer, asked_at, answered_at, ver) "
                        "VALUES (?,?,?,?,?,'2')", (sid, uid, "yes", now.isoformat(), now.isoformat()))
        B.db.db.commit()
    except Exception:
        log.exception("web pub")


# ---------- отзывы с сайта ----------
# Ник или телефон видит только команда. Сайт получает только текст и язык одобренных отзывов.

RV_MIN, RV_MAX = 20, 1000
RV_LANG = {"ru": "русский", "uk": "украинский", "ro": "румынский", "en": "английский"}


def _rv_db():
    B.db.db.execute("CREATE TABLE IF NOT EXISTS web_reviews (n INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT, "
                    "status TEXT, lang TEXT, text TEXT, tg TEXT, phone TEXT, published TEXT, msgs TEXT)")
    B.db.db.commit()
    return B.db.db


def _rv_get(n: int) -> dict | None:
    cur = _rv_db().execute("SELECT * FROM web_reviews WHERE n=?", (n,))
    row = cur.fetchone()
    return dict(zip([c[0] for c in cur.description], row)) if row else None


def _digits(x) -> str:
    return re.sub(r"\D", "", str(x or ""))


def _rv_same(rv: dict, rec: dict) -> bool:
    """Этот отзыв оставил тот же человек, что и анкету? Сравниваем ник и телефон."""
    ans = rec.get("answers") or {}
    where = f"{rec.get('username') or ''} {ans.get('contact_value') or ''}".lower()
    tg, ph = (rv.get("tg") or "").lower(), _digits(rv.get("phone"))
    if tg and tg in re.findall(r"[a-z]\w{3,31}", where):
        return True
    return len(ph) >= 9 and ph[-9:] in _digits(ans.get("contact_value"))


def _rv_subs(rv: dict) -> list[str]:
    out = []
    for (d,) in _rv_db().execute("SELECT data FROM submissions ORDER BY n DESC").fetchall():
        try:
            rec = json.loads(d)
            if rec.get("id") and _rv_same(rv, rec):
                nm = str((rec.get("answers") or {}).get("name") or "").strip()
                out.append(escape(f"{rec['id']} {nm}".strip()))
        except Exception:
            continue
    return out[:5]


def _rv_card(rv: dict, ask: str = ""):
    """Карточка отзыва для команды и кнопки под ней."""
    n, on = rv["n"], rv["status"] == "ok"
    head = f"⭐️ <b>Отзыв №{n}</b> · " + ("✅ <b>на сайте</b>" if on else "ждёт вашего решения")
    who = []
    if rv["tg"]:
        who.append(f"Telegram: @{escape(rv['tg'])}")
    if rv["phone"]:
        who.append(f"Телефон / WhatsApp: {escape(rv['phone'])}")
    if rv["tg"] or rv["phone"]:
        subs = _rv_subs(rv)
        who.append("Анкета в боте: " + (", ".join(subs) if subs else "не нашлась, проверьте, что человек был в Круге"))
    text = (f"{head}\n\n" + ("👤 <b>Кто написал (видите только вы)</b>\n" + "\n".join(who) + "\n\n" if who else "")
            + f"💬 <b>Отзыв</b> ({RV_LANG.get(rv['lang'], rv['lang'])})\n{escape(rv['text'])}")
    if not on:
        text += "\n\n<i>Есть имена или контакты? Ответьте на это сообщение текстом без них, я заменю.</i>"
    kb = InlineKeyboardBuilder()
    if ask:
        text += "\n\n❗️ " + ("Убрать отзыв с сайта? Он сотрётся." if on else "Точно не публиковать? Отзыв сотрётся.")
        kb.button(text="🗑 Да, стереть", callback_data=f"wrv:del:{n}")
        kb.button(text="Нет, оставить", callback_data=f"wrv:back:{n}")
    elif on:
        kb.button(text="Убрать с сайта", callback_data=f"wrv:ask:{n}")
    else:
        kb.button(text="✅ Да, опубликовать", callback_data=f"wrv:ok:{n}")
        kb.button(text="❌ Нет, не публиковать", callback_data=f"wrv:ask:{n}")
    kb.adjust(1)
    return text, kb.as_markup()


async def _rv_send(bot, n: int, chats=None):
    """Прислать карточку и запомнить, где она лежит: потом её обновим во всех чатах команды."""
    rv = _rv_get(n)
    msgs = json.loads(rv["msgs"] or "[]")
    text, kb = _rv_card(rv)
    for chat_id in chats or B.ADMIN_IDS:
        try:
            m = await bot.send_message(chat_id, text, reply_markup=kb, disable_web_page_preview=True)
            msgs.append([chat_id, m.message_id])
        except Exception:
            log.exception("review card")
    _rv_db().execute("UPDATE web_reviews SET msgs=? WHERE n=?", (json.dumps(msgs[-20:]), n))
    B.db.db.commit()


async def _rv_edit(bot, msgs, text: str, kb=None):
    for chat_id, mid in msgs:
        try:
            await bot.edit_message_text(text, chat_id=chat_id, message_id=mid, reply_markup=kb,
                                        disable_web_page_preview=True)
        except Exception as e:
            if "not modified" not in str(e):
                log.warning("review edit: %s", e)


async def _rv_refresh(bot, n: int):
    rv = _rv_get(n)
    if rv:
        await _rv_edit(bot, json.loads(rv["msgs"] or "[]"), *_rv_card(rv))


def _rv_text(v) -> str:
    t = re.sub(r"[ \t]+", " ", str(v or "").replace("\r", "")).strip()
    return re.sub(r"\s*\n\s*\n\s*", "\n\n", t)


async def save_review(bot, data: dict) -> dict:
    lang = data.get("lang") if data.get("lang") in LANGS else "ru"
    text = _rv_text(data.get("text"))
    if not RV_MIN <= len(text) <= RV_MAX:
        raise BadForm("text", "text")
    tg = re.sub(r"^(https?://)?(t\.me|telegram\.me)/", "", str(data.get("tg") or "").strip(), flags=re.I)
    tg = re.sub(r"[/?].*$", "", tg.lstrip("@"))
    phone = str(data.get("phone") or "").strip()[:30]
    if tg and not re.fullmatch(r"[A-Za-z]\w{3,31}", tg, flags=re.A):
        raise BadForm("nick", "tg")
    if phone and (len(_digits(phone)) < 8 or re.search(r"[^\d\s()+.\-]", phone)):
        raise BadForm("phone", "phone")
    if not tg and not phone:
        raise BadForm("contact", "tg")
    if data.get("consent") is not True:
        raise BadForm("consent", "consent")
    c = _rv_db()
    n = c.execute("INSERT INTO web_reviews (created, status, lang, text, tg, phone, msgs) VALUES (?,?,?,?,?,?,?)",
                  (datetime.now(timezone.utc).isoformat(), "new", lang, text, tg, phone, "[]")).lastrowid
    c.commit()
    asyncio.create_task(_rv_send(bot, n))
    return {"ok": True}


@web_router.callback_query(F.data.startswith("wrv:"))
async def cb_review(c: CallbackQuery):
    if c.from_user.id not in B.ADMIN_IDS:
        await c.answer()
        return
    _, act, num = c.data.split(":")
    n, conn = int(num), _rv_db()
    rv = _rv_get(n)
    if not rv:
        await c.answer("Этого отзыва уже нет")
        await _rv_edit(c.bot, [[c.message.chat.id, c.message.message_id]], f"🗑 Отзыв №{n} стёрт")
        return
    here = [c.message.chat.id, c.message.message_id]
    msgs = json.loads(rv["msgs"] or "[]")
    if here not in msgs:
        msgs.append(here)
    if act == "ask":
        await c.answer()
        await _rv_edit(c.bot, [here], *_rv_card(rv, ask="1"))
    elif act == "back":
        await c.answer()
        await _rv_edit(c.bot, [here], *_rv_card(rv))
    elif act == "ok":
        conn.execute("UPDATE web_reviews SET status='ok', published=?, msgs=? WHERE n=?",
                     (datetime.now(timezone.utc).isoformat(), json.dumps(msgs), n))
        conn.commit()
        await c.answer("Опубликован на сайте")
        await _rv_refresh(c.bot, n)
    elif act == "del":
        conn.execute("DELETE FROM web_reviews WHERE n=?", (n,))
        conn.commit()
        await c.answer("Стёрт")
        await _rv_edit(c.bot, msgs, f"🗑 Отзыв №{n} " + ("убран с сайта и стёрт" if rv["status"] == "ok"
                                                       else "не опубликован и стёрт") + ".")


def _rv_reply(m: Message) -> bool:
    r = m.reply_to_message
    return bool(m.from_user and m.from_user.id in (B.ADMIN_IDS if B else []) and m.text and not m.text.startswith("/")
                and r and r.from_user and r.from_user.is_bot and re.match(r"⭐️? ?Отзыв №\d+", r.text or ""))


@web_router.message(_rv_reply)
async def on_review_edit(m: Message):
    """Команда ответила на карточку отзыва новым текстом."""
    n = int(re.search(r"№(\d+)", m.reply_to_message.text)[1])
    text = _rv_text(m.text)
    if not _rv_get(n):
        await m.answer(f"Отзыва №{n} уже нет.")
        return
    if not RV_MIN <= len(text) <= RV_MAX:
        await m.answer(f"Нужен весь текст отзыва, от {RV_MIN} до {RV_MAX} знаков. Сейчас {len(text)}. Текст не изменён.")
        return
    B.db.db.execute("UPDATE web_reviews SET text=? WHERE n=?", (text, n))
    B.db.db.commit()
    await _rv_send(m.bot, n, [m.chat.id])


@web_router.message(Command("otzyv"))
async def cmd_review_add(m: Message, command: CommandObject):
    if m.from_user.id not in B.ADMIN_IDS:
        return
    text = _rv_text(command.args)
    if not RV_MIN <= len(text) <= RV_MAX:
        await m.answer(f"Так: <code>/otzyv текст отзыва</code> (от {RV_MIN} до {RV_MAX} знаков), без имён и контактов. "
                       f"Добавляйте только отзыв, на публикацию которого человек согласился.\n\nВсе отзывы: /otzyvy")
        return
    ro = re.search(r"[ăâîșțşţ]", text.lower())
    lang = ("uk" if re.search(r"[іїєґ]", text.lower()) else "ru") if re.search(r"[а-яё]", text.lower()) else ("ro" if ro else "en")
    n = _rv_db().execute("INSERT INTO web_reviews (created, status, lang, text, tg, phone, msgs) "
                         "VALUES (?,?,?,?,'','','[]')",
                         (datetime.now(timezone.utc).isoformat(), "new", lang, text)).lastrowid
    B.db.db.commit()
    await _rv_send(m.bot, n, [m.chat.id])


@web_router.message(Command("otzyvy"))
async def cmd_reviews(m: Message):
    if m.from_user.id not in B.ADMIN_IDS:
        return
    rows = _rv_db().execute("SELECT n, status FROM web_reviews ORDER BY status='new' DESC, n DESC").fetchall()
    on = sum(r[1] == "ok" for r in rows)
    await m.answer(f"⭐️ Отзывы: на сайте <b>{on}</b>, ждут решения <b>{len(rows) - on}</b>." +
                   ("" if rows else "\nФорма для отзывов: https://thecirclero.com/#review") +
                   ("\nПоказываю последние 15." if len(rows) > 15 else ""), disable_web_page_preview=True)
    for n, _ in rows[:15]:
        await _rv_send(m.bot, n, [m.chat.id])
        await asyncio.sleep(0.1)


def _wipe_with_reviews(before, bot):
    """Человек удалил анкету: у его отзыва стираем ник и телефон. Текст без имени остаётся, его убирают по просьбе."""
    def wipe(uid: int):
        try:
            recs = [json.loads(r[0]) for r in B.db.db.execute("SELECT data FROM submissions WHERE user_id=?", (uid,))]
            recs.append({"username": B.db.get(uid).get("username")})
        except Exception:
            recs = []
        out = before(uid)
        try:
            c, hit = _rv_db(), []
            for (n,) in c.execute("SELECT n FROM web_reviews WHERE tg!='' OR phone!=''").fetchall():
                rv = _rv_get(n)
                if any(_rv_same(rv, r) for r in recs):
                    hit.append(n)
                    c.execute("UPDATE web_reviews SET tg='', phone='' WHERE n=?", (n,))
            c.commit()
            for n in hit:
                asyncio.get_running_loop().create_task(_rv_refresh(bot, n))
        except Exception:
            log.exception("review wipe")
        return out
    return wipe


# ---------- человек с сайта открыл бота ----------

@web_router.message(CommandStart(deep_link=True), F.text.contains("web_"))
async def start_from_site(m: Message, command: CommandObject):
    token, uid = (command.args or "")[4:], m.from_user.id
    async with _link_lock:
        row = _db().execute("SELECT n, sub_id, linked, pub FROM web_forms WHERE token=?", (token,)).fetchone()
        rec = B.db.get_submission(row[1]) if row and row[1] else None
        if not rec or (row[2] and row[2] != uid):  # ссылка чужая или анкету уже удалили — обычное начало
            await B.send_lang_choice(m.bot, m.chat.id) if B.db.get(uid)["stage"] == "lang" else await B.cmd_call(m)
            return
        first = not row[2]
        if first:
            old = rec["user_id"]
            rec["user_id"], rec["username"] = uid, m.from_user.username
            c = B.db.db
            c.execute("UPDATE submissions SET user_id=?, data=? WHERE n=?",
                      (uid, json.dumps(rec, ensure_ascii=False), int(rec["id"].replace("TC-", ""))))
            c.execute("UPDATE web_forms SET linked=? WHERE n=?", (uid, row[0]))
            s = B.db.get(old)
            s.update(username=m.from_user.username, tg_name=m.from_user.full_name)
            B.db.save(uid, s)
            c.execute("DELETE FROM sessions WHERE user_id=?", (old,))
            c.execute("UPDATE video_consent SET user_id=? WHERE sub_id=?", (uid, rec["id"])) if row[3] else None
            c.commit()
            if rec.get("src"):
                B._src_visit(uid, rec["src"])
    lang = rec.get("lang", "ru")
    if first:
        who = f"@{m.from_user.username}" if m.from_user.username else escape(m.from_user.full_name or "")
        await B._notify_admins(m.bot, f"🔗 {rec['id']} {escape(str(rec['answers'].get('name') or ''))} — анкета с сайта, "
                                      f"теперь в боте: {who} (id <code>{uid}</code>)")
        try:
            if await B.show_channel(m.bot, uid):
                key = "channel_m_form" if rec["answers"].get("gender") == "m" else "channel_f_form"
                await m.answer(calls.tx(key, lang), reply_markup=B.channel_kb(lang))
        except Exception:
            log.exception("web channel")
    if await B.booking_on():
        await B.offer_booking(m.bot, uid, rec, intro=first)
    else:
        await m.answer(B.T.FINISHED[lang], reply_markup=B.team_kb(lang, B.prefill_for(rec)))


# ---------- приём анкеты ----------

def _cors(req, resp):
    o = (req.headers.get("Origin") or "").rstrip("/")
    if o in ORIGINS:
        resp.headers.update({"Access-Control-Allow-Origin": o, "Vary": "Origin",
                             "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                             "Access-Control-Allow-Headers": "Content-Type", "Access-Control-Max-Age": "86400"})
    return resp


def _json(req, data: dict, status: int = 200):
    return _cors(req, web.json_response(data, status=status))


def _too_many(ip: str) -> bool:
    now, q = time.monotonic(), _hits[ip]
    while q and now - q[0] > 3600:
        q.popleft()
    if len(_hits) > 5000:
        _hits.clear()
    return len(q) >= PER_HOUR


async def form(req):
    if (req.headers.get("Origin") or "").rstrip("/") not in ORIGINS:
        return _json(req, {"ok": False, "error": "origin"}, 403)
    ip = (req.headers.get("X-Real-IP") or req.headers.get("X-Forwarded-For", "").split(",")[0] or req.remote or "").strip()
    if _too_many(ip):
        return _json(req, {"ok": False, "error": "later"}, 429)
    try:
        data = json.loads(await req.text())
        if data.get("company"):  # скрытое поле: его заполняют только роботы
            return _json(req, {"ok": True, "id": "", "link": ""})
        res = await save_form(req.app["bot"], data)
        _hits[ip].append(time.monotonic())
        return _json(req, res)
    except BadForm as e:
        return _json(req, {"ok": False, "error": e.code, "q": e.qid}, 422)
    except web.HTTPRequestEntityTooLarge:
        return _json(req, {"ok": False, "error": "photo"}, 413)
    except Exception:
        log.exception("Анкета с сайта не сохранилась")
        return _json(req, {"ok": False, "error": "server"}, 500)


async def review(req):
    if (req.headers.get("Origin") or "").rstrip("/") not in ORIGINS:
        return _json(req, {"ok": False, "error": "origin"}, 403)
    ip = "r:" + (req.headers.get("X-Real-IP") or req.headers.get("X-Forwarded-For", "").split(",")[0]
                 or req.remote or "").strip()
    if _too_many(ip):
        return _json(req, {"ok": False, "error": "later"}, 429)
    try:
        data = json.loads(await req.text())
        if data.get("company"):  # скрытое поле: его заполняют только роботы
            return _json(req, {"ok": True})
        res = await save_review(req.app["bot"], data)
        _hits[ip].append(time.monotonic())
        return _json(req, res)
    except BadForm as e:
        return _json(req, {"ok": False, "error": e.code, "q": e.qid}, 422)
    except Exception:
        log.exception("Отзыв с сайта не сохранился")
        return _json(req, {"ok": False, "error": "server"}, 500)


async def reviews(req):
    """Для сайта: только текст и язык одобренных отзывов. Имени, ника и номера здесь нет."""
    rows = _rv_db().execute("SELECT text, lang FROM web_reviews WHERE status='ok' ORDER BY published DESC LIMIT 200").fetchall()
    resp = _json(req, {"ok": True, "reviews": [{"t": t, "l": l} for t, l in rows]})
    resp.headers["Cache-Control"] = "no-store"
    return resp


async def options(req):
    return _cors(req, web.Response(status=204))


async def health(req):
    return web.Response(text="THE CIRCLE: ok")


# ---------- подключение к боту ----------

async def _no_telegram_yet(make_request, bot, method):
    """Человеку, который не открыл бота, ничего не отправляем — как если бы он бота заблокировал."""
    if is_web(getattr(method, "chat_id", None)):
        raise TelegramForbiddenError(method=method, message="Forbidden: web form, Telegram not opened yet")
    return await make_request(bot, method)


_contacts_before = card.contacts_msg


def _contacts(rec: dict) -> str:
    text = _contacts_before(rec)
    if not is_web(rec.get("user_id")):
        return text
    lines = [x for x in text.split("\n") if "tg://user" not in x and "Telegram-аккаунт, с которого" not in x]
    return "\n".join(lines[:4] + ["🌐 Анкета с сайта, бот ещё не открыт — напишите по этому контакту"] + lines[4:])


async def setup(bot, dp, bot_module):
    """Вызывается из bot.py перед запуском."""
    global B
    B = bot_module
    _db()
    _rv_db()
    B._gdpr_wipe = _wipe_with_reviews(B._gdpr_wipe, bot)
    if len(B.ADMIN_COMMANDS) < 100 and all(c != "otzyvy" for c, _ in B.ADMIN_COMMANDS):
        B.ADMIN_COMMANDS.insert(1, ("otzyvy", "⭐️ Отзывы с сайта: опубликовать или убрать"))
    B._vc_init()
    card.contacts_msg = _contacts
    bot.session.middleware(_no_telegram_yet)
    dp.include_router(web_router)
    app = web.Application(client_max_size=MAX_BODY)
    app["bot"] = bot
    app.add_routes([web.get("/", health), web.post("/api/form", form), web.options("/api/form", options),
                    web.post("/api/review", review), web.options("/api/review", options),
                    web.get("/api/reviews", reviews)])
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "8080"))).start()
    log.info("Приём анкет с сайта включён")
    return runner
