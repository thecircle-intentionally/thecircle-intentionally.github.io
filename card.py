import re
"""Карточка кандидата, категории matching и вопросы для видеозвонка."""
from html import escape
from questions import QUESTIONS, BY_ID, CALL_TIME, display

LANG_NAMES = {"ru": "русский", "uk": "украинский", "en": "английский", "ro": "румынский"}
YESNO = {True: "да", False: "нет", None: "—"}


def _v(ans: dict, qid: str) -> str:
    return display(BY_ID[qid], ans.get(qid))


def _e(s) -> str:
    return escape(str(s))


def categories(ans: dict) -> dict:
    db, imp, pref, bonus = [], [], [], []

    # 🔴 DEAL BREAKERS
    db.append(f"Ищет: {_v(ans, 'looking_for')}")
    if ans.get("has_kids") == "yes":
        db.append("Есть свои дети")
    if ans.get("want_kids") == "no":
        db.append("Не хочет детей")
    elif ans.get("want_kids") == "yes":
        db.append("Хочет детей" + (" — партнёр тоже должен хотеть" if ans.get("p_no_kids") == "no" else ""))
    if ans.get("p_kids") == "no":
        db.append("Не рассматривает партнёра с детьми")
    if ans.get("smoking") in ("yes", "sometimes", "vape"):
        db.append(f"Курение: {_v(ans, 'smoking')}")
    if ans.get("long_distance") == "no":
        db.append(f"Только партнёр из своего города/страны ({_v(ans, 'city')}, {_v(ans, 'country')})")
    if ans.get("religion_importance") == "key":
        db.append(f"Религия принципиальна: {_v(ans, 'religion')}")
    if ans.get("stop_factors"):
        db.append(f"Стоп-факторы: {_v(ans, 'stop_factors')}")
    if ans.get("unacceptable"):
        db.append(f"Неприемлемо: {_v(ans, 'unacceptable')}")

    # 🟠 IMPORTANT — строки только для вопросов, на которые человек ответил
    # (часть вопросов убрана из анкеты 11.11.2026 — их пустые строки не показываем)
    def has(*keys):
        return any(ans.get(k) not in (None, "", []) for k in keys)

    imp.append(f"Возраст партнёра: {_v(ans, 'p_age')}")
    if has("marriage"):
        imp.append(f"Брак: {_v(ans, 'marriage')}")
    if has("readiness"):
        imp.append(f"Готовность к серьёзным отношениям: {_v(ans, 'readiness')}")
    if has("five_years"):
        imp.append(f"Через 5 лет: {_v(ans, 'five_years')}")
    if has("life_goal"):
        imp.append(f"Главная цель: {_v(ans, 'life_goal')}")
    if has("finance", "p_finance_importance"):
        imp.append(f"Финансы в паре: {_v(ans, 'finance')}"
                   + (f"; фин. стабильность партнёра {_v(ans, 'p_finance_importance')}" if has("p_finance_importance") else ""))
    if has("chores"):
        imp.append(f"Быт: {_v(ans, 'chores')}")
    if has("career_importance", "p_career_importance", "p_works_a_lot"):
        imp.append(f"Карьера: своя {_v(ans, 'career_importance')}, партнёра {_v(ans, 'p_career_importance')}; "
                   f"если партнёр много работает — {_v(ans, 'p_works_a_lot')}")
    imp.append(f"Переезд: {_v(ans, 'relocate')}" + (f" ({_v(ans, 'relocate_where')})" if ans.get("relocate_where") else "")
               + (f"; жить в будущем: {_v(ans, 'future_place')}" if has("future_place") else ""))
    if has("time_together", "personal_space"):
        imp.append(f"Время вместе: {_v(ans, 'time_together')}"
                   + (f"; личное пространство {_v(ans, 'personal_space')}" if has("personal_space") else ""))
    if has("conflict", "apologize"):
        imp.append(f"В конфликте: {_v(ans, 'conflict')}" + (f"; признаёт неправоту: {_v(ans, 'apologize')}" if has("apologize") else ""))
    imp.append(f"Алкоголь: {_v(ans, 'alcohol')}")
    if ans.get("religion_importance") == "desirable":
        imp.append(f"Религия желательно общая: {_v(ans, 'religion')}")

    # 🟡 PREFERENCE
    pref += [
        f"Рост партнёра: {_v(ans, 'p_height')}",
        *([f"Вес партнёра: {_v(ans, 'p_weight')}"] if ans.get("p_weight") else []),
        f"Типаж: {_v(ans, 'p_build')}",
        f"Внешность: {_v(ans, 'p_looks')}",
    ]

    # 🟢 BONUS
    bonus += [
        f"Интересы: {_v(ans, 'interests')}",
        *([f"Свободное время: {_v(ans, 'free_time')}"] if ans.get("free_time") else []),
        f"Родом из: {_v(ans, 'origin')}",
        f"Языки: {_v(ans, 'languages')}",
    ]
    return {"db": db, "imp": imp, "pref": pref, "bonus": bonus}


SHORT = 25  # ответ короче — стоит раскрыть на звонке
KEY_OPEN = ["serious_meaning", "give_partner", "five_years", "lesson", "ideal_partner", "fidelity",
            "about_relations", "past_future"]


def clarify(ans: dict) -> list[str]:
    out = []
    r = ans.get("readiness")
    if isinstance(r, int) and r <= 6:
        out.append(f"Готовность к отношениям {r}/10 — что сейчас мешает?")
    if ans.get("looking_for") == "see":
        out.append("Цель «познакомиться и посмотреть» — проверить серьёзность намерений")
    if ans.get("unfinished") in ("yes", "divorce"):
        out.append(f"Незавершённые отношения: {_v(ans, 'unfinished')} — уточнить статус")
    if ans.get("want_kids") == "unsure" or ans.get("marriage") == "unsure":
        out.append("Не определился(-ась) насчёт детей / брака")
    if ans.get("want_kids") == "yes" and ans.get("p_no_kids") in ("yes", "depends"):
        out.append("Хочет детей, но готов(а) к партнёру, который не хочет, — насколько это принципиально?")
    if ans.get("has_kids") == "yes":
        out.append("Есть дети — как устроена жизнь с ними, какое место в ней займёт партнёр?")
    if ans.get("long_distance") in ("yes", "depends") and ans.get("relocate") == "no":
        out.append("Открыт(а) к партнёру из другого города, но не к переезду — кто будет переезжать?")
    if ans.get("conflict") == "withdraw" or ans.get("apologize") == "hard":
        out.append("Поведение в конфликте: закрывается / трудно извиняться — обсудить примеры")
    f = ans.get("p_finance_importance")
    if isinstance(f, int) and f >= 8:
        out.append(f"Высокий запрос на фин. стабильность партнёра ({f}/10) — конкретные ожидания?")
    if ans.get("smoking") in ("yes", "sometimes", "vape") or ans.get("alcohol") == "regular":
        out.append("Курение / регулярный алкоголь — уточнить частоту")
    pa, age = ans.get("p_age"), ans.get("age")
    if pa and isinstance(age, int):
        lo, hi = pa
        if lo - age > 10 or age - (hi or lo) > 15:
            out.append(f"Запрос по возрасту ({display(BY_ID['p_age'], pa)}) сильно отличается от своего ({age}) — почему?")
    if (ans.get("past_serious") in ("marriage", "serious") and not BY_ID["breakup_reason"].off
            and ans.get("breakup_reason") in (None, "__skip__")):
        out.append("Не назвал(а) причину окончания прошлых отношений")
    for qid in KEY_OPEN:
        v = ans.get(qid)
        if isinstance(v, str) and v != "__skip__" and len(v) < SHORT:
            out.append(f"Короткий ответ на «{BY_ID[qid].label}» — раскрыть подробнее")
    return out


def _gender(ans):
    return {"m": "Мужчина", "f": "Женщина"}.get(ans.get("gender"), "—")


def team_card(rec: dict) -> str:
    """Карточка для команды. Контактов и фото здесь нет — они отдельным сообщением."""
    ans = rec["answers"]
    c = categories(ans)
    kids = _v(ans, "has_kids") + (f" ({_v(ans, 'kids_details')})" if ans.get("kids_details") else "")
    want = _v(ans, "want_kids") + (f", сколько: {_v(ans, 'kids_count')}" if ans.get("kids_count") else "")
    L = [
        f"🗂 <b>АНКЕТА {rec['id']}</b> · {_gender(ans)} ищет {_v(ans, 'seeking').lower()}",
        *([f"📣 Пришёл(ла) за кандидатом: <b>{_e(ans['came_for'])}</b>"]
          if ans.get("came_for") not in (None, "", "__skip__") else []),
        *([f"🔗 Пришёл(ла) по ссылке из видео кандидата {_e(rec['src'])}"] if rec.get("src") else []),
        f"<i>язык анкеты: {LANG_NAMES.get(rec['lang'], rec['lang'])}</i>",
        "",
        f"📅 Удобное время для звонка: <b>{display(CALL_TIME, ans.get('call_time'))}</b>",
        ("🌐 Анкета с сайта: <b>напишите человеку сами</b>, на сайте обещан ответ за 1–2 дня" if rec.get("web") else
         f"⏳ Участник должен написать вам сам — ждите сообщение с номером <b>{rec['id']}</b>"),
        *([f"💶 Условия для мужчин (39 € вступление после звонка): <b>приняты</b>"] if ans.get("men_terms") else []),
        "",
        "<b>CANDIDATE PROFILE</b>",
        f"Имя: {_e(_v(ans, 'name'))}",
        f"Возраст: {_v(ans, 'age')}",
        f"Знак зодиака: {_v(ans, 'zodiac')}",
        f"Город: {_e(_v(ans, 'city'))}, {_e(_v(ans, 'country'))}",
        f"Откуда: {_e(_v(ans, 'origin'))}",
        f"Языки: {_e(_v(ans, 'languages'))}",
        f"Рост / вес: {_v(ans, 'height')} / {_v(ans, 'weight')}",
        f"Телосложение: {_e(_v(ans, 'build'))}; волосы: {_e(_v(ans, 'hair'))}; глаза: {_e(_v(ans, 'eyes'))}",
        f"Дети: {_e(kids)}",
        f"Хочет детей: {want}",
        f"Курение / алкоголь: {_v(ans, 'smoking')} / {_v(ans, 'alcohol')}",
        f"Тату: {_v(ans, 'tattoos')}",
        f"Профессия: {_e(_v(ans, 'occupation'))}",
        f"Интересы: {_e(_v(ans, 'interests'))}",
        f"Цели: {_e(_v(ans, 'life_goal'))}",
        f"Что ищет: {_v(ans, 'looking_for')}",
        f"Готовность: {_v(ans, 'readiness')}",
        f"Что даст партнёру: {_e(_v(ans, 'give_partner'))}",
        "",
        "<b>PARTNER PREFERENCES</b>",
        f"Возраст: {_v(ans, 'p_age')}",
        f"Рост: {_v(ans, 'p_height')}",
        f"Вес: {_e(_v(ans, 'p_weight'))}",
        f"Национальность: {_e(_v(ans, 'p_nationality'))}",
        *([f"Моряк: {_v(ans, 'p_sailor')}"] if ans.get("p_sailor") else []),
        f"С детьми: {_v(ans, 'p_kids')}; не хочет детей: {_v(ans, 'p_no_kids')}"
        + (f"; другое кол-во детей: {_v(ans, 'p_diff_kids')}" if ans.get("p_diff_kids") else ""),
        f"География: другой город/страна — {_v(ans, 'long_distance')}; переезд — {_v(ans, 'relocate')}",
        f"Типаж: {_e(_v(ans, 'p_build'))}",
        f"Ценности (топ-5): {_e(_v(ans, 'top_qualities'))}",
        f"Цели: {_e(_v(ans, 'five_years'))}",
        "",
        "🔴 <b>DEAL BREAKERS</b>",
        *[f"• {_e(x)}" for x in c["db"]],
        "",
        "🟠 <b>IMPORTANT</b>",
        *[f"• {_e(x)}" for x in c["imp"]],
        "",
        "🟡 <b>PREFERENCE</b>",
        *[f"• {_e(x)}" for x in c["pref"]],
        "",
        "🟢 <b>BONUS</b>",
        *[f"• {_e(x)}" for x in c["bonus"]],
        "",
        *(["💬 <b>О СЕРЬЁЗНЫХ ОТНОШЕНИЯХ, ВЕРНОСТИ И НЕПРИЕМЛЕМОМ</b>", _e(_v(ans, "about_relations")), ""]
          if ans.get("about_relations") else []),
        *(["💬 <b>ПРОШЛЫЕ ОТНОШЕНИЯ И ЖИЗНЬ ЧЕРЕЗ 5 ЛЕТ</b>", _e(_v(ans, "past_future")), ""]
          if ans.get("past_future") else []),
        "💬 <b>ПОРТРЕТ ЖЕЛАЕМОГО ПАРТНЁРА</b>",
        _e(_v(ans, "ideal_partner")),
        "",
        "📞 <b>VIDEO CALL — WHAT TO CLARIFY</b>",
        *([f"{i}. {_e(x)}" for i, x in enumerate(clarify(ans), 1)] or ["Явных вопросов нет — пройтись по анкете."]),
        "",
        (f"📷 Фото: нет — пришлёт после звонка" if rec.get("photo_later") else
         f"📷 Фото: {len(rec.get('photos', []))} шт. · показывать команде и при знакомстве: {YESNO[rec.get('photo_internal')]}"),
        "Полные ответы — в файле ниже. Контакты — отдельным сообщением.",
    ]
    # пустые строки вида «Цели: —» (вопросы, которых больше нет в анкете) не показываем
    keep = {"Возраст", "Имя"}
    L = [x for x in L if not (re.fullmatch(r"[^:<•]{1,40}: —", x) and x.split(":")[0] not in keep)]
    return "\n".join(L)


def contacts_msg(rec: dict) -> str:
    ans = rec["answers"]
    tg = f"@{rec['username']}" if rec.get("username") else "без username"
    return "\n".join([
        f"🔒 <b>КОНТАКТЫ {rec['id']} — только для команды, не публиковать</b>",
        f"Имя: {_e(_v(ans, 'name'))}",
        f"Предпочтительный способ связи: {_v(ans, 'contact_method')}",
        f"Контакт: <code>{_e(_v(ans, 'contact_value'))}</code>",
        f"Telegram-аккаунт, с которого заполнена анкета: {_e(tg)} (id <code>{rec['user_id']}</code>)",
        f'<a href="tg://user?id={rec["user_id"]}">Открыть профиль в Telegram</a>',
        "",
        f"Согласие: фото внутри проекта — {YESNO[rec.get('photo_internal')]}",
    ])


def public_draft(rec: dict) -> str:
    """Анонимный черновик для публичной карточки: без имени, контактов и фото."""
    ans = rec["answers"]
    return "\n".join([
        f"📝 <b>Черновик публичной карточки {rec['id']}</b> (без имени, контактов и фото)",
        "",
        f"{_gender(ans)} №__, {_v(ans, 'age')}",
        f"Знак зодиака: {_v(ans, 'zodiac')}",
        f"Город: {_e(_v(ans, 'city'))}",
        f"Сфера: {_e(_v(ans, 'occupation'))}",
        f"Языки: {_e(_v(ans, 'languages'))}",
        f"Увлечения: {_e(_v(ans, 'interests'))}",
        f"Ищет: {_v(ans, 'looking_for').lower()}",
        f"Главное в партнёре: {_e(_v(ans, 'top_qualities')).lower()}",
        f"Ищет {'мужчину' if ans.get('seeking') == 'm' else 'женщину'} {_v(ans, 'p_age')} лет",
    ])


def full_text(rec: dict) -> str:
    ans = rec["answers"]
    lines = [f"THE CIRCLE — анкета {rec['id']}", f"Дата: {rec['created']}",
             f"Язык анкеты: {LANG_NAMES.get(rec['lang'], rec['lang'])}", ""]
    block = None
    from engine import ORDER  # порядок, в котором вопросы задаются в анкете
    for q in sorted(QUESTIONS, key=lambda x: (x.block, ORDER.index(x.id) if x.id in ORDER else 999)):
        if q.private or q.id not in ans:
            continue
        if q.block != block:
            block = q.block
            from questions import BLOCKS
            lines += ["", f"=== {BLOCKS[block]['ru'].upper()} ==="]
        lines.append(f"• {q.label}: {display(q, ans[q.id])}")
    lines += ["", f"• Удобное время для звонка: {display(CALL_TIME, ans.get('call_time'))}"]
    lines += ["", "=== ВИДЕОЗВОНОК: УТОЧНИТЬ ===", *[f"{i}. {x}" for i, x in enumerate(clarify(ans), 1)]]
    return "\n".join(lines)


# ---------- строки для Google Таблицы ----------
# Блок 13 (персональный поиск) — в самом конце строки, чтобы не сдвигать старые колонки
# Новые вопросы (тату, национальность, моряк) — тоже в самый конец, чтобы старые строки не съехали
TAIL_IDS = ["tattoos", "p_nationality", "p_sailor", "came_for", "about_relations", "past_future"]
PROFILE_COLS = [q for q in QUESTIONS if not q.private and q.block != 13 and q.id not in TAIL_IDS]
EXTRA_COLS = [q for q in QUESTIONS if q.block == 13]
TAIL_COLS = [BY_ID[i] for i in TAIL_IDS]


def sheet_profile_row(rec: dict) -> tuple[list, list]:
    ans = rec["answers"]
    c = categories(ans)
    header = ["ID", "Дата", "Язык"] + [q.label for q in PROFILE_COLS] + [
        "DEAL BREAKERS", "IMPORTANT", "PREFERENCE", "BONUS", "Уточнить на звонке",
        "Фото, шт.", "Фото внутри проекта", "Фото публично", "Статус"] + [q.label for q in EXTRA_COLS] + ["Удобное время", "Условия вступления (мужчины)"] + \
        [q.label for q in TAIL_COLS]
    row = [rec["id"], rec["created"], LANG_NAMES.get(rec["lang"], rec["lang"])] + \
          [display(q, ans.get(q.id)) if q.id in ans else "" for q in PROFILE_COLS] + [
          "\n".join(c["db"]), "\n".join(c["imp"]), "\n".join(c["pref"]), "\n".join(c["bonus"]),
          "\n".join(clarify(ans)), len(rec.get("photos", [])),
          YESNO[rec.get("photo_internal")], YESNO[rec.get("photo_public")], "Новая"] + \
          [display(q, ans.get(q.id)) if q.id in ans else "" for q in EXTRA_COLS] + \
          [display(CALL_TIME, ans.get("call_time")) if ans.get("call_time") else "",
           "приняты" if ans.get("men_terms") else ""] + \
          [display(q, ans.get(q.id)) if q.id in ans else "" for q in TAIL_COLS]
    return header, row


def sheet_contact_row(rec: dict) -> tuple[list, list]:
    ans = rec["answers"]
    header = ["ID", "Дата", "Пол", "Имя", "Способ связи", "Контакт", "Telegram", "Telegram ID",
              "Фото внутри проекта", "Фото публично"]
    row = [rec["id"], rec["created"], _gender(ans), _v(ans, "name"), _v(ans, "contact_method"), _v(ans, "contact_value"),
           f"@{rec['username']}" if rec.get("username") else "", str(rec["user_id"]),
           YESNO[rec.get("photo_internal")], YESNO[rec.get("photo_public")]]
    return header, row


def sheet_tab(rec: dict) -> str:
    """На какой лист таблицы писать анкету: женщины и мужчины — отдельно."""
    # Бот пишет на СВОИ листы, чтобы не трогать ваши размеченные листы «Женщины» / «Мужчины»
    return {"f": "Бот — Женщины", "m": "Бот — Мужчины"}.get(rec["answers"].get("gender"), "Бот — Анкеты")


# ======================= пост для Telegram-канала (анонимная карточка) =======================

_COUNTRIES = {  # ключ (как пишут люди) → (флаг, «из …», «в …», национальность м, национальность ж)
    "молдова": ("🇲🇩", "Молдовы", "Молдове", "Молдаванин", "Молдаванка"),
    "молдавия": ("🇲🇩", "Молдовы", "Молдове", "Молдаванин", "Молдаванка"),
    "moldova": ("🇲🇩", "Молдовы", "Молдове", "Молдаванин", "Молдаванка"),
    "украина": ("🇺🇦", "Украины", "Украине", "Украинец", "Украинка"),
    "україна": ("🇺🇦", "Украины", "Украине", "Украинец", "Украинка"),
    "ukraine": ("🇺🇦", "Украины", "Украине", "Украинец", "Украинка"),
    "румыния": ("🇷🇴", "Румынии", "Румынии", "", ""), "romania": ("🇷🇴", "Румынии", "Румынии", "", ""),
    "румунія": ("🇷🇴", "Румынии", "Румынии", "", ""),
    "англия": ("🇬🇧", "Англии", "Англии", "", ""), "великобритания": ("🇬🇧", "Великобритании", "Великобритании", "", ""),
    "uk": ("🇬🇧", "Великобритании", "Великобритании", "", ""), "england": ("🇬🇧", "Англии", "Англии", "", ""),
    "италия": ("🇮🇹", "Италии", "Италии", "", ""), "італія": ("🇮🇹", "Италии", "Италии", "", ""),
    "германия": ("🇩🇪", "Германии", "Германии", "", ""), "німеччина": ("🇩🇪", "Германии", "Германии", "", ""),
    "польша": ("🇵🇱", "Польши", "Польше", "", ""), "польща": ("🇵🇱", "Польши", "Польше", "", ""),
    "испания": ("🇪🇸", "Испании", "Испании", "", ""), "іспанія": ("🇪🇸", "Испании", "Испании", "", ""),
    "франция": ("🇫🇷", "Франции", "Франции", "", ""), "франція": ("🇫🇷", "Франции", "Франции", "", ""),
    "португалия": ("🇵🇹", "Португалии", "Португалии", "", ""), "чехия": ("🇨🇿", "Чехии", "Чехии", "", ""),
    "болгария": ("🇧🇬", "Болгарии", "Болгарии", "", ""), "бельгия": ("🇧🇪", "Бельгии", "Бельгии", "", ""),
    "ирландия": ("🇮🇪", "Ирландии", "Ирландии", "", ""), "австрия": ("🇦🇹", "Австрии", "Австрии", "", ""),
    "нидерланды": ("🇳🇱", "Нидерландов", "Нидерландах", "", ""), "голландия": ("🇳🇱", "Голландии", "Голландии", "", ""),
    "кипр": ("🇨🇾", "Кипра", "Кипре", "", ""), "израиль": ("🇮🇱", "Израиля", "Израиле", "", ""),
    "турция": ("🇹🇷", "Турции", "Турции", "", ""), "сша": ("🇺🇸", "США", "США", "", ""),
    "литва": ("🇱🇹", "Литвы", "Литве", "", ""), "латвия": ("🇱🇻", "Латвии", "Латвии", "", ""),
    "эстония": ("🇪🇪", "Эстонии", "Эстонии", "", ""), "греция": ("🇬🇷", "Греции", "Греции", "", ""),
    "швейцария": ("🇨🇭", "Швейцарии", "Швейцарии", "", ""), "дания": ("🇩🇰", "Дании", "Дании", "", ""),
    "норвегия": ("🇳🇴", "Норвегии", "Норвегии", "", ""), "швеция": ("🇸🇪", "Швеции", "Швеции", "", ""),
    "финляндия": ("🇫🇮", "Финляндии", "Финляндии", "", ""), "канада": ("🇨🇦", "Канады", "Канаде", "", ""),
}


def _country(txt: str):
    k = (txt or "").strip().lower().replace("ё", "е")
    for key, val in _COUNTRIES.items():
        if k == key or k.startswith(key) or key in k.split():
            return val
    return None


def _years(n) -> str:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return str(n)
    w = "год" if n % 10 == 1 and n % 100 != 11 else "года" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "лет"
    return f"{n} {w}"


def _low(s: str) -> str:
    return s[:1].lower() + s[1:] if s and s != "—" else s


def _has(ans: dict, qid: str) -> bool:
    return ans.get(qid) not in (None, "", "__skip__", [])


_LOOKING = {"serious": "Ищет серьёзные отношения.", "marriage": "Ищет отношения с перспективой брака.",
            "family": "Хочет создать семью.", "see": "Хочет познакомиться и посмотреть, как сложится."}
_TIME = {"max": "проводить вместе как можно больше времени", "evenings": "вместе вечера и выходные",
         "balance": "баланс совместного времени и личного пространства", "independent": "много личного времени"}
_FIN = {"separate": "финансы полностью раздельно", "shared": "всё общее", "partial": "финансы частично общие",
        "man": "больше ответственности в финансах берёт мужчина", "woman": "больше ответственности в финансах берёт женщина"}
_SMOKE = {"no": "не курит", "quit": ("бросил", "бросила"), "sometimes": "иногда", "yes": "курит", "vape": "вейп / IQOS"}
_ALC = {"no": "не употребляет", "rarely": "редко", "social": "по праздникам или в компании", "regular": "регулярно"}
_PBUILD_W = {"athletic": "спортивное", "slim": "стройное", "average": "среднее", "strong": "крепкое", "any": "не важно"}
_PKIDS = {"yes": "подходит", "no": "не подходит", "depends": "зависит от ситуации"}
_NAT = {"ua": "только украинцы", "md": "только молдаване", "ua_md": "украинцы и молдаване",
        "eu": "европейцы / иностранцы", "any": "не важно"}


def _lowlist(s: str) -> str:
    return ", ".join(x.strip().lower() for x in s.split(",")) if s and s != "—" else s


def channel_post(rec: dict, number: str = "__") -> str:
    """Анонимный пост для Telegram-канала в формате THE CIRCLE. Номер кандидата команда ставит сама."""
    ans = rec["answers"]
    male = ans.get("gender") == "m"
    v = lambda q: _e(_v(ans, q)) if _has(ans, q) else ""  # noqa: E731

    # заголовок: #Кандидат49 | 31 год | 🇲🇩 Из Молдовы в Англии
    home, live = _country(ans.get("origin", "")), _country(ans.get("country", ""))
    if home and live and home[1] != live[1]:
        place = f"{home[0]} Из {home[1]} в {live[2]}"
    elif home and live:
        nat = home[3] if male else home[4]
        place = f"{home[0]} {nat} в {live[2]}" if nat else f"{home[0]} {_e(ans.get('country', ''))}"
    else:
        place = " · ".join(x for x in (_e(ans.get("origin", "")), _e(ans.get("country", ""))) if x)
    head = f"#{'Кандидат' if male else 'Кандидатка'}{number} | {_years(ans.get('age'))}" + (f" | {place}" if place else "")

    # 👨 О нём
    about = []
    if _has(ans, "city") or _has(ans, "country"):
        about.append("Живёт: " + ", ".join(x for x in (v("city"), v("country")) if x) + ".")
    if _has(ans, "occupation"):
        about.append(f"Работа: {_low(v('occupation')).rstrip('.')}.")
    if _has(ans, "interests"):
        about.append(v("interests").rstrip(".") + ".")

    # дети одной строкой
    kids = []
    if ans.get("has_kids") == "yes":
        kids.append("есть дети" + (f" ({v('kids_details')})" if _has(ans, "kids_details") else ""))
    elif ans.get("has_kids") == "no":
        kids.append("детей нет")
    kids.append({"yes": "хочет детей", "no": "детей не хочет", "unsure": "пока не решил(а) про детей"}.get(ans.get("want_kids"), ""))
    kids_line = ", ".join(k for k in kids if k)

    # ❤️ Что хочет
    want = []
    if _has(ans, "looking_for"):
        want.append(_LOOKING.get(ans["looking_for"], f"Ищет: {_low(v('looking_for'))}."))
    if _has(ans, "about_relations"):
        want.append(v("about_relations").rstrip(".") + ".")
    pair = [_TIME.get(ans.get("time_together"), _low(v("time_together"))) if _has(ans, "time_together") else "",
            _FIN.get(ans.get("finance"), _low(v("finance"))) if _has(ans, "finance") else ""]
    if any(pair):
        want.append("В паре: " + ", ".join(p for p in pair if p) + ".")
    sm = _SMOKE.get(ans.get("smoking"), _low(v("smoking")))
    sm = sm[0 if male else 1] if isinstance(sm, tuple) else sm

    # данные
    zod = _v(ans, "zodiac") if _has(ans, "zodiac") else ""
    zsym, _, zname = zod.partition(" ")
    data = [
        f"📏 Рост: {v('height')} см" if _has(ans, "height") else "",
        f"⚖️ Вес: {v('weight')} кг" if _has(ans, "weight") else "",
        f"{zsym}️ Знак зодиака: {_e(zname)}" if zname else "",
        f"🗣 Языки: {_lowlist(v('languages'))}" if _has(ans, "languages") else "",
        f"👶 Дети: {kids_line}" if kids_line else "",
        f"🚬 Курение: {sm}" if _has(ans, "smoking") else "",
        f"🍷 Алкоголь: {_ALC.get(ans.get('alcohol'), _low(v('alcohol')))}" if _has(ans, "alcohol") else "",
        f"✈️ Переезд: {_low(v('relocate'))}" if _has(ans, "relocate") else "",
        f"💍 Брак: {_low(v('marriage'))}" if _has(ans, "marriage") else "",
    ]

    # 👩 Какую ищет
    seek = []
    if _has(ans, "p_age"):
        seek.append(f"Возраст: {v('p_age')} лет")
    if _has(ans, "p_height"):
        seek.append(f"Рост: {v('p_height')} см")
    if _has(ans, "p_weight"):
        seek.append(f"Вес: {v('p_weight')}")
    if _has(ans, "p_build") and isinstance(ans["p_build"], list):
        seek.append("Телосложение: " + ", ".join(_PBUILD_W.get(x, str(x).lower()) for x in ans["p_build"]))
    if _has(ans, "p_nationality"):
        seek.append(f"Национальность: {_NAT.get(ans['p_nationality'], _low(v('p_nationality')))}")
    if _has(ans, "p_kids"):
        seek.append(f"{'Женщина' if male else 'Мужчина'} с детьми: {_PKIDS.get(ans['p_kids'], _low(v('p_kids')))}")
    for q in ("p_looks", "ideal_partner"):
        if _has(ans, q):
            seek.append(v(q).rstrip(".") + ".")

    stop = _lowlist(v("stop_factors")) if _has(ans, "stop_factors") else ""

    blocks = [head, ""]
    if about:
        blocks += [f"{'👨 О нём' if male else '👩 О ней'}", " ".join(about), ""]
    if want:
        blocks += ["❤️ Что хочет", " ".join(want), ""]
    if any(data):
        blocks += [x for x in data if x] + [""]
    if seek:
        blocks += [f"{'👩 Какую женщину ищет' if male else '👨 Какого мужчину ищет'}"] + seek + [""]
    if stop:
        blocks += ["🚫 Не подходит", stop[:1].upper() + stop[1:] + ".", ""]
    blocks.append(f"🎥 {'Готов' if male else 'Готова'} к знакомству через The Circle")
    return "\n".join(blocks)
