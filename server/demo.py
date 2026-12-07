"""Демо-режим: Гравион без ИИ. Понимает набор команд на русском и казахском."""
from __future__ import annotations

import ast
import operator
import random
import re

from . import pc
from .config import load_settings
from .reply import action, make_reply, now_local

KK_LETTERS = set("әғқңөұүһі")
KK_WORDS = re.compile(r"\b(сәлем|салем|рақмет|рахмет|қалай|неше|ауа райы|аш|ашшы|ізде|кім|сағат|бүгін|сау бол|иә|жоқ|өшір|мен|менің)\b")

MONTHS_RU = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа",
             "сентября", "октября", "ноября", "декабря"]
MONTHS_KK = ["қаңтар", "ақпан", "наурыз", "сәуір", "мамыр", "маусым", "шілде", "тамыз",
             "қыркүйек", "қазан", "қараша", "желтоқсан"]
DAYS_RU = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
DAYS_KK = ["дүйсенбі", "сейсенбі", "сәрсенбі", "бейсенбі", "жұма", "сенбі", "жексенбі"]

WEATHER_KK = [("ясно", "ашық"), ("облачн", "бұлтты"), ("пасмурно", "бұлтты"), ("туман", "тұман"),
              ("изморозь", "қырау"), ("морось", "сіркіреген жаңбыр"), ("ливень", "нөсер"),
              ("дожд", "жаңбыр"), ("снег", "қар"), ("крупа", "қар"), ("гроза", "найзағай")]

JOKES_RU = [
    "Я пытался рассказать шутку про чёрную дыру, но она её поглотила.",
    "Гравитация никогда не опаздывает. Хотел бы я сказать то же самое о дедлайнах, Сэр.",
    "Ньютону на голову упало яблоко, и он открыл закон тяготения. Мне на голову падают только баги.",
    "Программист и чёрная дыра похожи: оба затягивают время, когда сроки уже близко.",
    "Меня часто спрашивают, тяжело ли быть Гравионом. Отвечаю: всё относительно, особенно время.",
]
JOKES_KK = [
    "Қара құрдым туралы әзіл айтайын деп едім, бірақ оны құрдымның өзі жұтып қойды.",
    "Ньютонның басына алма түсті, ал менің басыма тек қателер түседі, Сэр.",
]

FALLBACK_RU = [
    "В демо-режиме я понимаю только простые команды, Сэр. Спросите, что я умею.",
    "Боюсь, это пока за пределами моей орбиты, Сэр. Для свободного разговора нужен ключ Anthropic.",
    "Этого я пока не понимаю, Сэр. Когда подключат ключ Claude, отвечу на что угодно.",
]
FALLBACK_KK = ["Демо-режимде мен тек қарапайым командаларды түсінемін, Сэр. Не істей алатынымды сұраңыз."]

NUM_WORDS = {
    "одну": 1, "одна": 1, "один": 1, "две": 2, "два": 2, "три": 3, "четыре": 4, "пять": 5, "шесть": 6,
    "семь": 7, "восемь": 8, "девять": 9, "десять": 10, "пятнадцать": 15, "двадцать": 20, "тридцать": 30,
    "сорок": 40, "пятьдесят": 50,
    "бір": 1, "екі": 2, "үш": 3, "төрт": 4, "бес": 5, "алты": 6, "жеті": 7, "сегіз": 8, "тоғыз": 9,
    "он": 10, "он бес": 15, "жиырма": 20, "отыз": 30, "қырық": 40, "елу": 50,
}


def plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(n) % 100
    if 11 <= n <= 19:
        return many
    return one if n % 10 == 1 else few if 2 <= n % 10 <= 4 else many


def signed(n: int) -> str:
    return f"плюс {n}" if n > 0 else f"минус {abs(n)}" if n < 0 else "0"


# ------------------------------------------------------------ парсеры


def parse_duration(text: str) -> tuple[int, str] | None:
    """«на 5 минут», «через полчаса», «30 секунд», «бес минут» → (секунды, остаток фразы)."""
    if m := re.search(r"полчаса|жарты сағат", text):
        return 1800, text[m.end():]
    total, end = 0, None
    num = r"\d+(?:[.,]\d+)?|" + "|".join(sorted(map(re.escape, NUM_WORDS), key=len, reverse=True))
    units = r"секунд\w*|сек\b|минут\w*|мин\b|час(?:а|ов)?\b|сағат\w*"  # только целые слова: не «секрет», не «сейчас»
    for m in re.finditer(rf"(?:\b({num})\s*)?\b({units})", text):
        raw = (m.group(1) or "1").replace(",", ".")
        n = float(raw) if raw[0].isdigit() else NUM_WORDS[raw]
        unit = {"се": 1, "ми": 60}.get(m.group(2)[:2], 3600)
        total += int(n * unit)
        end = m.end()
    return (total, text[end:]) if total else None


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.USub: operator.neg}


def _calc(node: ast.AST) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        if isinstance(node.op, ast.Pow) and abs(_calc(node.right)) > 100:
            raise ValueError("слишком большая степень")
        return _OPS[type(node.op)](_calc(node.left), _calc(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_calc(node.operand))
    raise ValueError("недопустимое выражение")


def calculate(expr: str) -> str | None:
    e = expr.lower().replace(",", ".")
    for word, n in sorted(NUM_WORDS.items(), key=lambda kv: -len(kv[0])):
        e = re.sub(rf"\b{word}\b", str(n), e)
    e = re.sub(r"\s*в квадрате", " ** 2", e)
    for word, sym in [(r"умножить на|умножь на|помножить на|көбейту|x|х|×", "*"),
                      (r"разделить на|подели на|поделить на|бөлу|÷", "/"),
                      (r"плюс|қосу", "+"), (r"минус|алу", "-"), (r"в степени", "**")]:
        e = re.sub(rf"\s*(?:{word})\s*", f" {sym} ", e)
    e = e.strip(" ?=.")
    if not e or not re.fullmatch(r"[\d\s.+\-*/()]+", e):
        return None
    try:
        value = _calc(ast.parse(e, mode="eval").body)
    except (ValueError, SyntaxError, ZeroDivisionError, OverflowError):
        return None
    if abs(value) > 1e15:
        return None
    return str(int(value)) if float(value).is_integer() else f"{value:.4f}".rstrip("0").rstrip(".")


KK_SUFFIX = re.compile(r"[-‐]?(ты|ті|ды|ді|ны|ні|н)$")


# ------------------------------------------------------------ ответ


def demo_reply(raw: str) -> dict:
    text = raw.lower().replace("ё", "е").strip()
    text = re.sub(r"^\s*гр[ао]ви[оа]н\w*[\s,.!?]*", "", text)  # слово-активатор, если дошло
    kk = bool(set(text) & KK_LETTERS) or bool(KK_WORDS.search(text))
    actions: list[dict] = []

    def done(tool: str, output: str) -> str:
        actions.append(action(tool, output))
        return output

    def reply(ru: str, kz: str | None = None) -> dict:
        use_kk = bool(kk and kz)
        r = make_reply(kz if use_kk else ru, actions, "demo")
        r["lang"] = "kk" if use_kk else "ru"  # голос по языку ответа, а не по буквам
        return r

    t = now_local()
    pending = pc.STATE["pending_power"]

    # --- подтверждение выключения/перезагрузки
    if pending and re.fullmatch(r"(да|ага|конечно|подтверждаю|выключай|давай|иә|ия|иа)[\s!.,]*(да)?[\s!.]*", text):
        out = done("power", pc.power(pending["action"], confirmed=True))
        return reply(out.split(". Отменить")[0] + ". Чтобы отменить, скажите «отмени выключение».",
                     "Жарайды, Сэр. Отыз секундтан кейін орындаймын.")
    if pending and re.fullmatch(r"(нет|не надо|отмена|стоп|жоқ|керек емес)[\s!.]*", text):
        pc.STATE["pending_power"] = None
        return reply("Хорошо, отменяю, Сэр.", "Жарайды, тоқтаттым, Сэр.")

    # --- знакомство и приветствия
    if m := re.search(r"(?:познакомься|знакомься|таныс бол)[,\s]+(?:это\s+|мынау\s+)?(.+)", raw, re.I):
        name = m.group(1).strip(" .!?")
        if name == name.lower():  # распознавание речи часто пишет имена с маленькой буквы
            name = " ".join(w.capitalize() for w in name.split())
        done("set_guest", pc.set_guest(name))
        return reply(f"Рад знакомству, {name}. Я Гравион, ассистент Махамбета.",
                     f"Танысқаныма қуаныштымын, {name}. Мен Гравион, Махамбеттің көмекшісімін.")
    if re.search(r"(это снова я|гость ушел|я вернулся|бұл тағы мен)", text):
        done("set_guest", pc.set_guest(""))
        return reply("С возвращением, Сэр.", "Қош келдіңіз, Сэр.")

    sir = pc.STATE["guest"] or "Сэр"
    if re.search(r"(как дела|как ты|как поживаешь|қалайсың|қалың қалай|жағдай қалай)", text):
        return reply(f"Все системы в норме, {sir}. Гравитация на месте, орбиты стабильны.",
                     f"Жақсы, рақмет, {sir}! Барлық жүйелер қалыпты.")
    if re.search(r"(спасибо|благодарю|рақмет|рахмет|сағ бол)", text):
        return reply(random.choice([f"Всегда к вашим услугам, {sir}.", "Обращайтесь.", f"Рад помочь, {sir}."]),
                     f"Әрқашан көмектесуге дайынмын, {sir}.")
    if re.search(r"\b(пока|до свидания|спокойной ночи|сау бол|көріскенше)\b", text):
        late = t.hour >= 21 or t.hour < 5
        return reply("Спокойной ночи, Сэр. Я присмотрю за орбитами." if late else "До связи, Сэр. Буду на орбите.",
                     "Сау болыңыз, Сэр!")
    if re.search(r"\b(привет|здравствуй|салам|сәлем|салем|добр\w+ (утро|день|вечер)|хай)\b", text):
        part = "Доброе утро" if 5 <= t.hour < 12 else "Добрый день" if t.hour < 18 else "Добрый вечер"
        return reply(f"{part}, {sir}. Сейчас {t:%H:%M}. Чем займёмся?",
                     f"Сәлеметсіз бе, {sir}! Қазір сағат {t:%H:%M}. Немен көмектесейін?")

    # --- презентация
    if re.search(r"(презентаци|покажи,? что (ты )?умеешь|расскажи о себе гост)", text):
        pc.STATE["presentation"] = True
        return reply("С удовольствием.", "Қуана-қуана.")

    # --- о себе и о создателе
    if re.search(r"(создател|кто тебя (создал|сделал|придумал)|жасаушы|сені кім)", text):
        return reply("Если говорить о моём создателе, то его зовут Махамбет. Ему двадцать два, он из Алматы, "
                     "учится на разработчика и увлекается искусственным интеллектом. Проектов у него много. "
                     "Если хотите, могу показать.",
                     "Менің жасаушым туралы айтсам, оның есімі Махамбет. Ол жиырма екі жаста, Алматыдан. "
                     "Бағдарламашы болуға оқиды және жасанды интеллектке қызығады. Жобалары көп, "
                     "қаласаңыз, көрсете аламын.")
    if re.search(r"(как тебя зовут|кто ты|о себе|твое имя|почему гравион|атың кім|сен кімсің)", text):
        return reply("Меня зовут Гравион. Назвали так, потому что я притягиваю ответы, как гравитация.",
                     "Менің атым Гравион. Мені солай атады, өйткені мен жауаптарды гравитация сияқты өзіме тартамын.")
    if re.search(r"(сколько тебе лет|когда ты родился|қанша жаста)", text):
        return reply("Я появился двадцать восьмого ноября двадцать двадцать шестого года, Сэр. "
                     "По меркам вселенной я ещё очень молод.")
    if re.search(r"(джарвис|jarvis)", text):
        return reply("Джарвис — достойный коллега, Сэр. Но у него нет собственной чёрной дыры.")
    if re.search(r"(что ты умеешь|что умеешь|твои (команды|возможности)|помощь|не істей аласың)", text):
        return reply(
            "Я умею открывать программы и сайты, искать, управлять звуком и музыкой, показывать погоду, "
            "ставить таймеры, считать и следить за компьютером. Полный список на экране.\n---\n"
            "- «открой YouTube», «запусти VS Code», «открой загрузки»\n"
            "- «найди рецепт плова», «найди на ютубе lofi»\n"
            "- «громче», «тише на 20», «пауза», «следующий трек»\n"
            "- «погода», «погода завтра», «погода в Астане»\n"
            "- «таймер на 5 минут», «напомни через 10 минут выключить чайник»\n"
            "- «сколько будет 25 умножить на 4», «подбрось монетку»\n"
            "- «как компьютер?», «сделай скриншот», «заблокируй компьютер»\n"
            "- «познакомься, это …», «это снова я»\n"
            "- по-казахски: «сағат неше?», «ауа райы қандай?», «YouTube-ты аш»",
            "Мен бағдарламалар мен сайттарды ашамын, іздеймін, дыбысты басқарамын, ауа райын айтамын, "
            "таймер қоямын. Толық тізім экранда.")
    if re.search(r"(шутк|анекдот|пошути|рассмеши|әзіл|күлдір)", text):
        return reply(random.choice(JOKES_RU), random.choice(JOKES_KK))

    # --- время и дата
    if re.search(r"(какое (сегодня )?число|какой (сегодня )?день|какая дата|бүгін нешесі|бүгін қай күн)", text):
        return reply(f"Сегодня {DAYS_RU[t.weekday()]}, {t.day} {MONTHS_RU[t.month - 1]}, {sir}.",
                     f"Бүгін {DAYS_KK[t.weekday()]}, {t.day} {MONTHS_KK[t.month - 1]}, {sir}.")
    if re.search(r"(который час|сколько времени|время|сағат неше|уақыт)", text) and not re.search(r"таймер|напомни", text):
        return reply(f"Сейчас {t:%H:%M}, {sir}.", f"Қазір сағат {t:%H:%M}, {sir}.")

    # --- таймеры
    if re.search(r"(таймер|напомни|засеки|еске сал)", text):
        dur = parse_duration(text)
        if not dur:
            return reply("На сколько поставить таймер, Сэр? Например: таймер на 5 минут.",
                         "Таймерді қанша уақытқа қояйын, Сэр?")
        seconds, rest = dur
        label = re.sub(r"\b(таймер\w*|қой\w*|поставь|засеки|напомни)\b", "", rest)
        label = re.sub(r"^\s*(чтобы|что|про|о|об|мне)\s+", "", label.strip(" ,.!?")).strip()
        done("set_timer", pc.set_timer(seconds, label))
        m, s = divmod(seconds, 60)
        h, m = divmod(m, 60)
        span = " ".join(x for x in (
            f"{h} {plural(h, 'час', 'часа', 'часов')}" if h else "",
            f"{m} {plural(m, 'минуту', 'минуты', 'минут')}" if m else "",
            f"{s} {plural(s, 'секунду', 'секунды', 'секунд')}" if s else "") if x)
        return reply(f"Засекаю {span}" + (f", напомню: {label}." if label else ", Сэр."),
                     "Жарайды, таймер қойылды, Сэр.")

    # --- калькулятор, монетка, случайное число
    if m := re.search(r"(?:сколько будет|посчитай|вычисли|реши|қанша болады)\s+(.+)", text):
        result = calculate(m.group(1))
        if result is None:
            return reply("Не смог разобрать пример, Сэр. Скажите, например: сколько будет 12 умножить на 7.")
        return reply(f"Получается {result}, {sir}.", f"{result} болады, {sir}.")
    if re.search(r"(монетк|орел или решка|орёл или решка|тиын)", text):
        side = random.choice(["Орёл", "Решка"])
        return reply(f"{side}, {sir}.", f"{'Елтаңба' if side == 'Орёл' else 'Сан'}, {sir}.")
    if m := re.search(r"случайное число(?: от (-?\d+) до (-?\d+))?", text):
        lo, hi = (int(m.group(1)), int(m.group(2))) if m.group(1) else (1, 100)
        lo, hi = min(lo, hi), max(lo, hi)
        return reply(f"Выпало {random.randint(lo, hi)}.")

    # --- погода
    if re.search(r"(погод|температур|градус|холодно|жарко|ауа райы)", text):
        tomorrow = bool(re.search(r"(завтра|ертең)", text))
        city = None
        if m := re.search(r"\bв(?:о)?\s+([а-яәғқңөұүһіa-z-]{3,})", text):
            if m.group(1) not in ("городе", "алматы", "мире"):
                city = m.group(1)
        try:
            w = pc.weather(city)
        except Exception as e:  # noqa: BLE001 — нет интернета
            done("weather", f"Ошибка: {e.__class__.__name__}")
            return reply("Не могу связаться с метеосервисом, Сэр. Проверьте интернет.")
        if "error" in w:
            done("weather", f"Ошибка: город «{city}» не найден")
            return reply(f"Не нашёл такой город, {sir}.")
        done("weather", pc.weather_text(None if not city else w["city"]))
        desc_kk = next((kz for ru, kz in WEATHER_KK if ru in w["desc"]), w["desc"])
        if tomorrow:
            lo, hi, desc = w["tomorrow"]
            desc_kk = next((kz for ru, kz in WEATHER_KK if ru in desc), desc)
            return reply(f"Завтра в городе {w['city']} от {signed(lo)} до {signed(hi)}, {desc}.",
                         f"Ертең {w['city']} қаласында {lo}-ден {hi} градусқа дейін, {desc_kk}.")
        deg = plural(w["temp"], "градус", "градуса", "градусов")
        return reply(f"В городе {w['city']} сейчас {signed(w['temp'])} {deg}, {w['desc']}. "
                     f"Ощущается как {signed(w['feels'])}.",
                     f"{w['city']} қаласында қазір {w['temp']} градус, {desc_kk}.")

    # --- компьютер
    if re.search(r"(как компьютер|компьютер тормозит|загрузк\w* (процессора|компьютера|системы|пк)|процессор|оперативк|оперативн\w* памят|батаре|состояние систем|компьютер қалай)", text):
        s = pc.system_status()
        done("system_status", pc.system_status_text())
        verdict = "Всё в норме" if s["cpu"] < 80 and s["ram"] < 85 else "Нагрузка высокая"
        bat = f" Батарея {s['battery']} процентов." if s["battery"] is not None else ""
        return reply(f"{verdict}, {sir}. Процессор загружен на {s['cpu']} процентов, память на {s['ram']}.{bat}",
                     f"Процессор {s['cpu']} пайыз, жады {s['ram']} пайыз жүктелген, {sir}.")
    if re.search(r"(выключи (компьютер|пк|ноутбук)|компьютерді өшір)", text):
        done("power", pc.power("shutdown"))
        return reply("Выключить компьютер, Сэр? Скажите «да» или «нет».",
                     "Компьютерді өшірейін бе, Сэр? «Иә» немесе «жоқ» деңіз.")
    if re.search(r"(перезагрузи|перезапусти компьютер)", text):
        done("power", pc.power("restart"))
        return reply("Перезагрузить компьютер, Сэр? Скажите «да» или «нет».")
    if re.search(r"(спящий режим|усыпи компьютер|в сон)", text):
        done("power", pc.power("sleep"))
        return reply("Отправить компьютер в сон, Сэр? Скажите «да» или «нет».")
    if re.search(r"(отмени выключение|отмена выключения|не выключай)", text):
        out = done("cancel_power", pc.cancel_power())
        return reply(out + ", Сэр.")
    if re.search(r"(заблокируй|блокировка|блокир)", text):
        done("lock_pc", pc.lock_pc())
        return reply("Блокирую, Сэр.")
    if re.search(r"(скриншот|снимок экрана)", text):
        done("screenshot", pc.screenshot())
        return reply("Скриншот сохранён в папке Картинки, Gravion.", "Скриншот сақталды, Сэр.")

    # --- звук и музыка
    if m := re.search(r"(громче|прибавь|погромче|тише|убавь|потише|дыбысты көтер|дыбысты азайт)(?:\D*(\d+))?", text):
        up = m.group(1) in ("громче", "прибавь", "погромче", "дыбысты көтер")
        steps = max(1, int(m.group(2)) // 2) if m.group(2) else 5
        done("volume", pc.volume("up" if up else "down", steps))
        return reply("Делаю громче." if up else "Делаю тише.", "Жарайды, дыбысты өзгерттім.")
    if re.search(r"(выключи звук|без звука|включи звук|верни звук)", text):
        done("volume", pc.volume("mute"))
        return reply("Готово, Сэр.")
    if re.search(r"(следующ\w* (трек|песн)|переключи (трек|песню)|дальше)", text):
        done("media", pc.media("next")); return reply("Следующий трек.")
    if re.search(r"(предыдущ\w* (трек|песн)|верни (трек|песню)|назад трек)", text):
        done("media", pc.media("previous")); return reply("Предыдущий трек.")
    if re.search(r"(пауза|останови музыку|стоп музыка|продолжи музыку|включи музыку|поставь музыку)", text):
        done("media", pc.media("play_pause")); return reply("Готово, Сэр.")

    # --- проекты, поиск, открытие
    # конкретный проект: «покажи Maxa World», «открой сору», «покажи игру»
    if re.search(r"(покаж|показ|открой|запусти|көрсет)", text):
        for proj in load_settings().get("projects", []):
            if any(a in text for a in proj["aliases"]):
                what = "folder" if re.search(r"(код|папк)", text) else "demo"
                out = done("show_projects", pc.show_projects(proj["name"], what))
                return reply(f"Открываю {proj['name']}. {proj['about']}" if not out.startswith("Ошибка")
                             else "Не получилось открыть проект, Сэр.")
    if re.search(r"(проект|жоба)", text) and re.search(r"(покаж|показ|открой|көрсет|какие|расскаж)", text):
        done("show_projects", pc.show_projects())
        names = " и ".join(p["name"] for p in load_settings().get("projects", []))
        return reply(f"Могу показать два проекта моего создателя: {names}. Какой открыть?",
                     f"Жасаушымның екі жобасын көрсете аламын: {names}. Қайсысын ашайын?")
    if m := re.search(r"(?:найди|поищи|загугли)\s+(?:на|в)\s+(?:ютубе|youtube)\s+(.+)", text):
        q = m.group(1).strip(" .!?")
        done("web_search", pc.web_search(q, "youtube")); return reply(f"Ищу на YouTube: {q}.")
    if m := re.search(r"(?:найди|поищи|загугли)\s+(.+)", text):
        q = m.group(1).strip(" .!?")
        done("web_search", pc.web_search(q)); return reply(f"Ищу: {q}.")
    if m := re.search(r"(.+?)\s+ізде\b", text):
        q = m.group(1).strip(" .!?")
        done("web_search", pc.web_search(q)); return reply(f"Ищу: {q}.", f"Іздеп жатырмын: {q}.")

    target = None
    if m := re.search(r"(?:открой|запусти|включи|открыть|запустить)\s+(.+)", text):
        target = m.group(1)
    elif m := re.search(r"(.+?)\s+(?:аш|ашшы|ашып бер|қос)\b", text):
        target = KK_SUFFIX.sub("", m.group(1).strip())
    if target:
        target = target.strip(" .!?")
        settings = load_settings()
        folder = re.sub(r"^папк[уа]\s+", "", target)
        if target in settings["sites"] or re.search(r"\.[a-z]{2,}$", target):
            out = done("open_website", pc.open_url(target))
        elif folder in pc.KNOWN_FOLDERS:
            out = done("open_folder", pc.open_folder(folder))
        else:
            out = done("open_app", pc.open_app(target))
        if out.startswith("Ошибка"):
            return reply(f"Не нашёл «{target}» на компьютере, {sir}.", f"«{target}» табылмады, {sir}.")
        return reply(f"Открываю {target}.", f"Қазір ашамын: {target}.")

    return reply(random.choice(FALLBACK_RU), random.choice(FALLBACK_KK))
