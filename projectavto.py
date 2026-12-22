"""
Купи Авто — подбор авто по назначению (20 категорий, 80 машин).
Источники: drom.ru + avito.ru.
Переключатель светлой/тёмной темы.
Запуск:  .venv\Scripts\python.exe -m uvicorn projectavto:app --reload --port 8000
"""

import re
import hashlib
import json
import asyncio
from datetime import datetime
from typing import Optional, List

from sqlalchemy import create_engine, Column, Integer, String, Float, DateTime, Text
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from apscheduler.schedulers.asyncio import AsyncIOScheduler
try:
    from playwright.async_api import async_playwright
    HAS_PLAYWRIGHT = True
except ImportError:
    HAS_PLAYWRIGHT = False

from fastapi import FastAPI, Depends, Query
from fastapi.responses import HTMLResponse
from fastapi.middleware.cors import CORSMiddleware

# =========================================================
# ======================= БАЗА ДАННЫХ =====================
# =========================================================

DATABASE_URL = "sqlite:///./kupi_avto.db"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


class Car(Base):
    __tablename__ = "cars"
    id = Column(Integer, primary_key=True, index=True)
    source = Column(String(50), index=True)
    external_id = Column(String(150), unique=True, index=True)
    title = Column(String(255))
    brand = Column(String(100))
    model = Column(String(100))
    year = Column(Integer)
    price = Column(Float)
    mileage = Column(Integer)
    region = Column(String(100))
    url = Column(Text)
    image_url = Column(Text)
    description = Column(Text)
    categories = Column(Text)  # JSON-список категорий
    parsed_at = Column(DateTime, default=datetime.utcnow)


Base.metadata.create_all(bind=engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def make_ext_id(prefix: str, value: str) -> str:
    h = hashlib.md5((value or "").encode("utf-8")).hexdigest()[:16]
    return f"{prefix}_{h}"


# =========================================================
# ============ 20 КАТЕГОРИЙ С ПЕРЕСЕЧЕНИЯМИ ===============
# =========================================================

CATEGORY_RULES = {
    "дача": {
        "name": "🏡 Для дачи",
        "description": "Универсалы, кроссоверы — большой багажник и клиренс",
        "keywords": ["universal", "wagon", "outback", "forester", "x5", "x6", "x7",
                     "qashqai", "x-trail", "rav4", "land cruiser", "patrol", "touareg",
                     "tiguan", "kodiaq", "sorento", "santa fe", "cx-5", "cx-9", "cr-v",
                     "pilot", "creta", "tucson", "karoq", "kuga", "xv",
                     "outlander", "asx", "sportage", "sequoia"],
    },
    "город": {
        "name": "🏙 Для города",
        "description": "Компактные хэтчбеки и седаны — экономичность и маневренность",
        "keywords": ["rio", "solaris", "polo", "jetta", "rapid", "fit", "civic",
                     "corolla", "mazda 3", "focus", "mondeo", "octavia", "fabia",
                     "golf", "tiida", "note", "elantra", "asx", "ceed", "swift",
                     "epica", "astra", "500", "cooper"],
    },
    "молодежь": {
        "name": "🏎 Для молодежи",
        "description": "Купе, спортивные седаны и хэтчбеки — стиль и динамика",
        "keywords": ["coupe", "sport", "gti", "rs", "m3", "m5", "m6", "amg", "s-line",
                     "type r", "civic type", "golf gti", "octavia rs", "bmw m",
                     "audi s", "mercedes amg", "mazda mx", "subaru wrx", "lancer evo",
                     "optima", "fusion", "lancer", "cls", "accord", "giulia"],
    },
    "семья": {
        "name": "👨‍👩‍👧‍👦 Для семьи",
        "description": "Минивэны, кроссоверы — вместимость и безопасность",
        "keywords": ["minivan", "odyssey", "sharan", "touran", "multivan", "caravelle",
                     "sorento", "pilot", "highlander", "pathfinder", "q7", "gle",
                     "volvo xc90", "land cruiser", "patrol", "cr-v", "outlander",
                     "tiguan", "kodiaq", "santa fe", "sportage", "tucson", "superb",
                     "passat", "explorer", "mondeo", "qx60", "mdx", "rx"],
    },
    "бездорожье": {
        "name": "🏔 Для бездорожья",
        "description": "Внедорожники — полный привод и высокий клиренс",
        "keywords": ["land cruiser", "patrol", "prado", "wrangler", "defender",
                     "discovery", "touareg", "x5", "gle", "glc", "q7", "range rover",
                     "forester", "outback", "x-trail", "duster", "niva", "hilux",
                     "x5", "x6", "x7", "glb", "gla", "sequoia", "lx", "escalade"],
    },
    "эконом": {
        "name": "⛽ Экономичный",
        "description": "Малолитражки — минимальный расход топлива",
        "keywords": ["rio", "solaris", "polo", "rapid", "fit", "yaris", "corolla",
                     "tiida", "note", "micra", "swift", "alto", "spark", "matiz",
                     "oka", "granta", "priora", "kalina", "vesta", "logan", "500"],
    },
    "город_дача": {
        "name": "🏙🏡 Город + Дача",
        "description": "Универсальные авто для города и выездов на природу",
        "base_categories": ["город", "дача"],
    },
    "семья_эконом": {
        "name": "👨‍👩‍👧‍👦⛽ Семья + Эконом",
        "description": "Вместительные, но экономичные авто для семьи",
        "base_categories": ["семья", "эконом"],
    },
    "молодежь_город": {
        "name": "🏎🏙 Молодежь + Город",
        "description": "Стильные и маневренные авто для города",
        "base_categories": ["молодежь", "город"],
    },
    "бездорожье_семья": {
        "name": "🏔👨‍👩‍👧‍👦 Бездорожье + Семья",
        "description": "Внедорожники для семейных путешествий",
        "base_categories": ["бездорожье", "семья"],
    },
    "дача_бездорожье": {
        "name": "🏡🏔 Дача + Бездорожье",
        "description": "Для дачи и легкого бездорожья",
        "base_categories": ["дача", "бездорожье"],
    },
    "город_эконом": {
        "name": "🏙⛽ Город + Эконом",
        "description": "Экономичные авто для города",
        "base_categories": ["город", "эконом"],
    },
    "семья_комфорт": {
        "name": "👨‍👩‍👧‍👦✨ Семья + Комфорт",
        "description": "Комфортные авто для семьи",
        "base_categories": ["семья"],
        "extra_keywords": ["passat", "camry", "accord", "superb", "kodiaq", "sorento",
                           "lexus", "genesis", "infiniti"],
    },
    "премиум": {
        "name": "💎 Премиум",
        "description": "Автомобили премиум-класса",
        "keywords": ["bmw", "mercedes", "audi", "lexus", "infiniti", "acura",
                     "range rover", "porsche", "maserati", "bentley", "rolls-royce",
                     "x5", "x6", "x7", "gle", "glc", "q7", "q8", "s-class", "e-class",
                     "jaguar", "alfa romeo", "mini", "genesis", "cadillac"],
    },
    "такси": {
        "name": "🚕 Для такси",
        "description": "Надежные и экономичные авто для работы",
        "keywords": ["rio", "solaris", "polo", "rapid", "octavia", "corolla", "camry",
                     "ceed", "elantra", "jetta", "focus", "mondeo", "logan"],
    },
    "путешествия": {
        "name": "✈️ Для путешествий",
        "description": "Комфортные авто для дальних поездок",
        "keywords": ["passat", "camry", "accord", "superb", "octavia", "kodiaq",
                     "outlander", "x-trail", "rav4", "cr-v", "santa fe", "sorento",
                     "land cruiser", "patrol", "rx", "qx60", "pilot", "pathfinder"],
    },
    "первый_авто": {
        "name": "🎓 Первый автомобиль",
        "description": "Простые и надежные авто для начинающих",
        "keywords": ["rio", "solaris", "polo", "rapid", "fit", "corolla", "civic",
                     "mazda 3", "focus", "octavia", "tiida", "note", "asx", "astra"],
    },
    "бизнес": {
        "name": "💼 Для бизнеса",
        "description": "Представительские авто для деловых поездок",
        "keywords": ["camry", "passat", "accord", "superb", "bmw 5", "mercedes e",
                     "audi a6", "lexus es", "infiniti q50", "genesis", "cls",
                     "escalade", "g80"],
    },
    "спорт_комфорт": {
        "name": "🏎✨ Спорт + Комфорт",
        "description": "Спортивные авто с комфортом",
        "keywords": ["bmw m", "mercedes amg", "audi s", "porsche", "cls", "m6",
                     "accord", "optima", "fusion", "giulia", "f-pace", "cayenne"],
    },
    "универсальный": {
        "name": "🌟 Универсальный",
        "description": "Подходит для любых задач",
        "base_categories": ["город", "дача", "семья"],
    },
}


def get_all_keywords(category_id: str) -> set:
    """Получает все ключевые слова для категории."""
    rules = CATEGORY_RULES.get(category_id, {})
    keywords = set(rules.get("keywords", []))
    for base_cat in rules.get("base_categories", []):
        base_rules = CATEGORY_RULES.get(base_cat, {})
        keywords.update(base_rules.get("keywords", []))
    keywords.update(rules.get("extra_keywords", []))
    return keywords


def classify_car(title: str) -> List[str]:
    """Определяет список категорий для автомобиля."""
    if not title:
        return ["город"]
    title_lower = title.lower()
    matched = []
    for cat_id, rules in CATEGORY_RULES.items():
        keywords = get_all_keywords(cat_id)
        for kw in keywords:
            if kw in title_lower:
                matched.append(cat_id)
                break
    if not matched:
        if any(w in title_lower for w in ["suv", "crossover", "jeep", "4x4", "awd"]):
            return ["бездорожье", "дача"]
        if any(w in title_lower for w in ["coupe", "sport", "gti", "rs"]):
            return ["молодежь"]
        return ["город"]
    return list(set(matched))


# =========================================================
# ============ ПОСТРОЕНИЕ ССЫЛОК ==========================
# =========================================================

def build_search_url(source: str, brand: str, model: str) -> str:
    query = f"{brand} {model}".strip()
    q = re.sub(r"\s+", "+", query)
    if source == "drom.ru":
        b = brand.lower().replace(" ", "_").strip("_")
        m = model.lower().replace(" ", "_").strip("_")
        return f"https://auto.drom.ru/{b}/{m}/"
    elif source == "avito.ru":
        return f"https://www.avito.ru/moskva/avtomobili?q={q}"
    return "https://auto.drom.ru"


# =========================================================
# ======================== ПАРСЕРЫ ========================
# =========================================================

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")


def clean_price(text: str) -> int:
    return int(re.sub(r"\D", "", text or "") or 0)


def find_year(text: str) -> Optional[int]:
    m = re.search(r"\b(19|20)\d{2}\b", text or "")
    return int(m.group()) if m else None


def extract_brand_model(title: str) -> tuple:
    if not title:
        return "", ""
    tokens = re.findall(r"[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё0-9\-]*", title)
    skip = {"mt", "at", "am", "tdi", "tsi", "tfsi", "xdrive", "sdrive",
            "quattro", "4motion", "4x4", "awd", "fwd", "rwd", "hybrid",
            "plug", "in", "the", "of", "and", "plus", "sport", "lux"}
    brand = model = ""
    for w in tokens:
        wl = w.lower()
        if len(wl) < 2 or wl in skip:
            continue
        if not brand:
            brand = w
        elif not model:
            model = w
            break
    return brand, model


async def scroll(page, times: int = 3):
    for _ in range(times):
        await page.mouse.wheel(0, 1200)
        await page.wait_for_timeout(800)




async def parse_drom_ru() -> List[dict]:
    if not HAS_PLAYWRIGHT:
        print("[парсер] Playwright недоступен — пропускаю")
        return []
    cars: List[dict] = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=["--no-sandbox"])
        page = await browser.new_page(user_agent=UA, viewport={"width": 1366, "height": 900})
        try:
            await page.goto("https://auto.drom.ru/", wait_until="domcontentloaded", timeout=60000)
            await page.wait_for_timeout(5000)
            await scroll(page)
            cards = await page.query_selector_all("[data-testid='listing-card'], .unit")
            print(f"[drom.ru] Найдено карточек: {len(cards)}")
            for card in cards[:30]:
                try:
                    a = await card.query_selector("a[href*='/auto/']")
                    p = await card.query_selector("[data-testid='listing-price'], .price, b")
                    img = await card.query_selector("img")
                    title = (await a.inner_text()).strip() if a else ""
                    price = clean_price(await p.inner_text() if p else "0")
                    src = await img.get_attribute("src") if img else ""
                    if not title or not price:
                        continue
                    brand, model = extract_brand_model(title)
                    categories = classify_car(title)
                    url = build_search_url("drom.ru", brand, model)
                    cars.append({
                        "source": "drom.ru",
                        "external_id": make_ext_id("drom", title),
                        "title": title, "brand": brand, "model": model,
                        "year": find_year(title), "price": price, "mileage": 0,
                        "region": "", "url": url,
                        "categories": json.dumps(categories, ensure_ascii=False),
                        "image_url": src, "description": "",
                    })
                except Exception:
                    continue
        except Exception as e:
            print(f"[drom.ru] Ошибка: {e}")
        finally:
            await browser.close()
    return cars


async def parse_avito_ru() -> List[dict]:
    if not HAS_PLAYWRIGHT:
        print("[парсер] Playwright недоступен — пропускаю")
        return []
    cars: List[dict] = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=["--no-sandbox"])
        page = await browser.new_page(user_agent=UA, viewport={"width": 1366, "height": 900})
        try:
            await page.goto("https://www.avito.ru/moskva/avtomobili", wait_until="domcontentloaded", timeout=60000)
            await page.wait_for_timeout(5000)
            if "captcha" in page.url.lower():
                print("[avito.ru] Капча — пропускаю")
                await browser.close()
                return []
            await scroll(page)
            cards = await page.query_selector_all("[data-marker='item'], .item_table")
            print(f"[avito.ru] Найдено карточек: {len(cards)}")
            for card in cards[:30]:
                try:
                    a = await card.query_selector("a[itemprop='url'], a[itemprop='name']")
                    p = await card.query_selector("[itemprop='price'], [data-marker='item-price']")
                    img = await card.query_selector("img")
                    title = (await a.inner_text()).strip() if a else ""
                    price = clean_price((await p.get_attribute("content") or await p.inner_text()) if p else "0")
                    src = await img.get_attribute("src") if img else ""
                    if not title or not price:
                        continue
                    brand, model = extract_brand_model(title)
                    categories = classify_car(title)
                    url = build_search_url("avito.ru", brand, model)
                    cars.append({
                        "source": "avito.ru",
                        "external_id": make_ext_id("avito", title),
                        "title": title, "brand": brand, "model": model,
                        "year": find_year(title), "price": price, "mileage": 0,
                        "region": "Москва", "url": url,
                        "categories": json.dumps(categories, ensure_ascii=False),
                        "image_url": src, "description": "",
                    })
                except Exception:
                    continue
        except Exception as e:
            print(f"[avito.ru] Ошибка: {e}")
        finally:
            await browser.close()
    return cars


PARSERS = [parse_drom_ru, parse_avito_ru]
_parse_lock = asyncio.Lock()


async def run_all_parsers():
    if _parse_lock.locked():
        print("[scheduler] Парсинг уже выполняется — пропуск")
        return
    async with _parse_lock:
        print("[scheduler] Запуск парсеров...")
        db: Session = SessionLocal()
        try:
            for func in PARSERS:
                try:
                    items = await func()
                    added = 0
                    for c in items:
                        if not c.get("external_id"):
                            continue
                        if db.query(Car).filter(Car.external_id == c["external_id"]).first():
                            continue
                        db.add(Car(**c))
                        added += 1
                    db.commit()
                    print(f"[{items[0]['source'] if items else '?'}] +{added} объявлений")
                except Exception as e:
                    print(f"[{func.__name__}] ошибка: {e}")
                    db.rollback()
        finally:
            db.close()


scheduler = AsyncIOScheduler()
scheduler.add_job(run_all_parsers, "interval", hours=1, id="parse_cars")

# =========================================================
# ======================== FASTAPI ========================
# =========================================================

app = FastAPI(title="Купи Авто")
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
)


@app.on_event("startup")
async def startup():
    # Парсеры отключены на хостинге (требуют много RAM)
    # scheduler.start()

    db = SessionLocal()
    try:
        if db.query(Car).count() == 0:
            # Загружаем демо-данные (только марка, модель и категории)
            raw = [
                ("drom.ru", "Toyota", "Land Cruiser", ["бездорожье", "семья", "путешествия", "бездорожье_семья"]),
                ("drom.ru", "Toyota", "Camry", ["семья", "бизнес", "путешествия", "семья_комфорт"]),
                ("drom.ru", "Toyota", "Corolla", ["город", "эконом", "первый_авто", "город_эконом", "семья_эконом"]),
                ("drom.ru", "Toyota", "RAV4",
                 ["дача", "город_дача", "путешествия", "семья", "универсальный", "дача_бездорожье"]),
                ("drom.ru", "Toyota", "Sequoia", ["бездорожье", "семья", "путешествия", "бездорожье_семья"]),
                ("drom.ru", "Nissan", "Qashqai", ["город", "город_дача", "первый_авто", "молодежь_город"]),
                ("drom.ru", "Nissan", "X-Trail", ["дача", "бездорожье", "семья", "путешествия", "дача_бездорожье"]),
                ("drom.ru", "Nissan", "Patrol", ["бездорожье", "путешествия"]),
                ("drom.ru", "Honda", "Civic", ["молодежь", "город", "первый_авто", "молодежь_город"]),
                ("drom.ru", "Honda", "CR-V", ["семья", "дача", "путешествия", "универсальный"]),
                ("drom.ru", "Honda", "Fit", ["эконом", "город", "первый_авто", "город_эконом", "семья_эконом"]),
                ("drom.ru", "Honda", "Odyssey", ["семья", "путешествия"]),
                ("drom.ru", "Chevrolet", "Epica", ["город", "семья", "семья_комфорт"]),
                ("drom.ru", "Mercedes-Benz", "CLS-Class", ["молодежь", "премиум", "спорт_комфорт", "бизнес"]),
                ("drom.ru", "Mazda", "CX-5", ["дача", "семья", "город_дача", "универсальный", "дача_бездорожье"]),
                ("drom.ru", "Mazda", "MX-5", ["молодежь", "спорт_комфорт"]),
                ("drom.ru", "Subaru", "Forester",
                 ["бездорожье", "дача", "семья", "дача_бездорожье", "бездорожье_семья"]),
                ("drom.ru", "Subaru", "XV", ["дача", "город_дача"]),
                ("drom.ru", "Subaru", "Outback", ["дача", "бездорожье", "путешествия", "дача_бездорожье"]),
                ("drom.ru", "Subaru", "Impreza", ["город", "молодежь", "первый_авто", "молодежь_город"]),
                ("drom.ru", "Mitsubishi", "Outlander", ["семья", "дача", "путешествия", "универсальный"]),
                ("drom.ru", "Mitsubishi", "ASX", ["город", "эконом", "первый_авто"]),
                ("drom.ru", "Mitsubishi", "Lancer", ["молодежь", "город", "молодежь_город"]),
                ("drom.ru", "Volkswagen", "Tiguan", ["семья", "дача", "семья_комфорт", "универсальный"]),
                ("drom.ru", "Volkswagen", "Polo", ["эконом", "город", "такси", "первый_авто", "семья_эконом"]),
                ("drom.ru", "Audi", "Q7", ["премиум", "семья", "бездорожье", "бизнес", "бездорожье_семья"]),
                ("drom.ru", "Audi", "A6", ["бизнес", "премиум", "комфорт", "семья_комфорт"]),
                ("drom.ru", "Lexus", "RX", ["премиум", "семья", "комфорт", "путешествия"]),
                ("drom.ru", "Lexus", "LX", ["премиум", "бездорожье", "семья", "бездорожье_семья"]),
                ("drom.ru", "Volvo", "XC90", ["семья", "бездорожье", "премиум", "бездорожье_семья", "универсальный"]),
                ("drom.ru", "Volvo", "XC60", ["семья", "премиум", "город_дача", "универсальный"]),
                ("drom.ru", "Jeep", "Wrangler", ["бездорожье", "молодежь", "путешествия"]),
                ("drom.ru", "Jeep", "Grand Cherokee", ["бездорожье", "семья", "премиум", "бездорожье_семья"]),
                ("drom.ru", "Land Rover", "Discovery",
                 ["бездорожье", "семья", "премиум", "путешествия", "бездорожье_семья"]),
                ("drom.ru", "Porsche", "Cayenne", ["премиум", "спорт_комфорт", "семья"]),
                ("drom.ru", "Infiniti", "QX60", ["премиум", "семья", "комфорт"]),
                ("drom.ru", "Cadillac", "Escalade", ["премиум", "семья", "бизнес"]),
                ("drom.ru", "Acura", "MDX", ["премиум", "семья", "бездорожье", "бездорожье_семья"]),
                ("drom.ru", "Genesis", "G80", ["премиум", "бизнес", "комфорт"]),
                ("avito.ru", "Kia", "Rio", ["эконом", "город", "такси", "первый_авто", "семья_эконом"]),
                ("avito.ru", "Kia", "Ceed", ["город", "молодежь", "первый_авто", "молодежь_город"]),
                ("avito.ru", "Kia", "Sportage", ["семья", "дача", "путешествия", "универсальный"]),
                ("avito.ru", "Kia", "Optima", ["молодежь", "бизнес", "комфорт"]),
                ("avito.ru", "Kia", "Sorento", ["семья", "бездорожье", "путешествия", "бездорожье_семья"]),
                ("avito.ru", "Hyundai", "Solaris", ["эконом", "город", "такси", "первый_авто", "семья_эконом"]),
                ("avito.ru", "Hyundai", "Creta", ["дача", "город_дача", "семья", "универсальный"]),
                ("avito.ru", "Hyundai", "Tucson", ["семья", "дача", "путешествия", "дача_бездорожье"]),
                ("avito.ru", "Hyundai", "Santa Fe", ["семья", "бездорожье", "комфорт", "бездорожье_семья"]),
                ("avito.ru", "Hyundai", "Elantra", ["город", "молодежь", "первый_авто", "молодежь_город"]),
                ("avito.ru", "Volkswagen", "Jetta", ["город", "семья", "комфорт"]),
                ("avito.ru", "Volkswagen", "Passat", ["семья", "бизнес", "путешествия", "семья_комфорт"]),
                ("avito.ru", "Volkswagen", "Touareg", ["бездорожье", "премиум", "семья", "бездорожье_семья"]),
                ("avito.ru", "Skoda", "Octavia", ["город", "семья", "такси", "первый_авто", "универсальный"]),
                ("avito.ru", "Skoda", "Rapid", ["эконом", "город", "такси", "семья_эконом"]),
                ("avito.ru", "Skoda", "Kodiaq", ["семья", "дача", "путешествия", "семья_комфорт", "универсальный"]),
                ("avito.ru", "Skoda", "Superb", ["семья", "бизнес", "комфорт"]),
                ("avito.ru", "Skoda", "Karoq", ["дача", "семья", "город_дача", "дача_бездорожье"]),
                ("avito.ru", "Ford", "Focus", ["город", "молодежь", "первый_авто", "молодежь_город"]),
                ("avito.ru", "Ford", "Mondeo", ["семья", "бизнес", "комфорт"]),
                ("avito.ru", "Ford", "Kuga", ["дача", "семья", "город_дача", "универсальный"]),
                ("avito.ru", "Ford", "Explorer", ["семья", "бездорожье", "путешествия", "бездорожье_семья"]),
                ("avito.ru", "Ford", "Fusion", ["молодежь", "город", "молодежь_город"]),
                ("avito.ru", "BMW", "M6", ["молодежь", "премиум", "спорт_комфорт"]),
                ("avito.ru", "BMW", "X5", ["бездорожье", "премиум", "семья", "бездорожье_семья"]),
                ("avito.ru", "Nissan", "Murano", ["семья", "комфорт", "путешествия"]),
                ("avito.ru", "Nissan", "Pathfinder", ["семья", "бездорожье", "путешествия", "бездорожье_семья"]),
                ("avito.ru", "Honda", "Pilot", ["семья", "бездорожье", "путешествия", "бездорожье_семья"]),
                ("avito.ru", "Mazda", "6", ["молодежь", "бизнес", "комфорт", "молодежь_город"]),
                ("avito.ru", "Mazda", "CX-9", ["семья", "премиум", "путешествия"]),
                ("avito.ru", "Subaru", "Legacy", ["город", "бездорожье", "комфорт", "дача_бездорожье"]),
                ("avito.ru", "Chevrolet", "Tahoe", ["семья", "бездорожье", "путешествия", "бездорожье_семья"]),
                ("avito.ru", "Renault", "Duster",
                 ["бездорожье", "эконом", "дача", "город_эконом", "дача_бездорожье", "семья_эконом"]),
                ("avito.ru", "Renault", "Logan", ["эконом", "такси", "первый_авто", "город_эконом", "семья_эконом"]),
                ("avito.ru", "Peugeot", "3008", ["семья", "город_дача", "комфорт", "универсальный"]),
                ("avito.ru", "Citroen", "C5 Aircross", ["семья", "комфорт", "путешествия"]),
                ("avito.ru", "Opel", "Astra", ["город", "молодежь", "первый_авто", "молодежь_город"]),
                ("avito.ru", "Fiat", "500", ["город", "эконом", "молодежь", "город_эконом", "молодежь_город"]),
                ("avito.ru", "Mini", "Cooper", ["город", "молодежь", "премиум", "молодежь_город"]),
                ("avito.ru", "Alfa Romeo", "Giulia", ["молодежь", "премиум", "спорт_комфорт"]),
                ("avito.ru", "Jaguar", "F-Pace", ["премиум", "семья", "спорт_комфорт"]),
            ]
            for i, (src, brand, model, categories) in enumerate(raw):
                url = build_search_url(src, brand, model)
                db.add(Car(
                    source=src,
                    external_id=f"seed_{i}",
                    title=f"{brand} {model}",
                    brand=brand,
                    model=model,
                    year=None,
                    price=0,
                    mileage=0,
                    region="",
                    url=url,
                    image_url="",
                    description="",
                    categories=json.dumps(categories, ensure_ascii=False),
                ))
            db.commit()
            print(f"[seed] добавлено {len(raw)} объявлений")
    finally:
        db.close()

@app.get("/api/categories")
def api_categories():
    return [
        {"id": cat_id, "name": data["name"], "description": data["description"]}
        for cat_id, data in CATEGORY_RULES.items()
    ]


@app.get("/api/sources")
def api_sources(db: Session = Depends(get_db)):
    return [s[0] for s in db.query(Car.source).distinct().all()]


@app.post("/api/parse")
async def api_parse():
    asyncio.create_task(run_all_parsers())
    return {"status": "started"}


@app.get("/api/seed")
def api_seed(db: Session = Depends(get_db)):
    if db.query(Car).count() > 0:
        return {"status": "already", "added": 0}

    raw = [
        # ====== drom.ru (40 объявлений) ======
        ("drom.ru", "Toyota", "Land Cruiser", ["бездорожье", "семья", "путешествия", "бездорожье_семья"]),
        ("drom.ru", "Toyota", "Camry", ["семья", "бизнес", "путешествия", "семья_комфорт"]),
        ("drom.ru", "Toyota", "Corolla", ["город", "эконом", "первый_авто", "город_эконом", "семья_эконом"]),
        ("drom.ru", "Toyota", "RAV4",
         ["дача", "город_дача", "путешествия", "семья", "универсальный", "дача_бездорожье"]),
        ("drom.ru", "Toyota", "Sequoia", ["бездорожье", "семья", "путешествия", "бездорожье_семья"]),
        ("drom.ru", "Nissan", "Qashqai", ["город", "город_дача", "первый_авто", "молодежь_город"]),
        ("drom.ru", "Nissan", "X-Trail", ["дача", "бездорожье", "семья", "путешествия", "дача_бездорожье"]),
        ("drom.ru", "Nissan", "Patrol", ["бездорожье", "путешествия"]),
        ("drom.ru", "Honda", "Civic", ["молодежь", "город", "первый_авто", "молодежь_город"]),
        ("drom.ru", "Honda", "CR-V", ["семья", "дача", "путешествия", "универсальный"]),
        ("drom.ru", "Honda", "Fit", ["эконом", "город", "первый_авто", "город_эконом", "семья_эконом"]),
        ("drom.ru", "Honda", "Odyssey", ["семья", "путешествия"]),
        ("drom.ru", "Chevrolet", "Epica", ["город", "семья", "семья_комфорт"]),
        ("drom.ru", "Mercedes-Benz", "CLS-Class", ["молодежь", "премиум", "спорт_комфорт", "бизнес"]),
        ("drom.ru", "Mazda", "CX-5", ["дача", "семья", "город_дача", "универсальный", "дача_бездорожье"]),
        ("drom.ru", "Mazda", "MX-5", ["молодежь", "спорт_комфорт"]),
        ("drom.ru", "Subaru", "Forester", ["бездорожье", "дача", "семья", "дача_бездорожье", "бездорожье_семья"]),
        ("drom.ru", "Subaru", "XV", ["дача", "город_дача"]),
        ("drom.ru", "Subaru", "Outback", ["дача", "бездорожье", "путешествия", "дача_бездорожье"]),
        ("drom.ru", "Subaru", "Impreza", ["город", "молодежь", "первый_авто", "молодежь_город"]),
        ("drom.ru", "Mitsubishi", "Outlander", ["семья", "дача", "путешествия", "универсальный"]),
        ("drom.ru", "Mitsubishi", "ASX", ["город", "эконом", "первый_авто"]),
        ("drom.ru", "Mitsubishi", "Lancer", ["молодежь", "город", "молодежь_город"]),
        ("drom.ru", "Volkswagen", "Tiguan", ["семья", "дача", "семья_комфорт", "универсальный"]),
        ("drom.ru", "Volkswagen", "Polo", ["эконом", "город", "такси", "первый_авто", "семья_эконом"]),
        ("drom.ru", "Audi", "Q7", ["премиум", "семья", "бездорожье", "бизнес", "бездорожье_семья"]),
        ("drom.ru", "Audi", "A6", ["бизнес", "премиум", "комфорт", "семья_комфорт"]),
        ("drom.ru", "Lexus", "RX", ["премиум", "семья", "комфорт", "путешествия"]),
        ("drom.ru", "Lexus", "LX", ["премиум", "бездорожье", "семья", "бездорожье_семья"]),
        ("drom.ru", "Volvo", "XC90", ["семья", "бездорожье", "премиум", "бездорожье_семья", "универсальный"]),
        ("drom.ru", "Volvo", "XC60", ["семья", "премиум", "город_дача", "универсальный"]),
        ("drom.ru", "Jeep", "Wrangler", ["бездорожье", "молодежь", "путешествия"]),
        ("drom.ru", "Jeep", "Grand Cherokee", ["бездорожье", "семья", "премиум", "бездорожье_семья"]),
        ("drom.ru", "Land Rover", "Discovery", ["бездорожье", "семья", "премиум", "путешествия", "бездорожье_семья"]),
        ("drom.ru", "Porsche", "Cayenne", ["премиум", "спорт_комфорт", "семья"]),
        ("drom.ru", "Infiniti", "QX60", ["премиум", "семья", "комфорт"]),
        ("drom.ru", "Cadillac", "Escalade", ["премиум", "семья", "бизнес"]),
        ("drom.ru", "Acura", "MDX", ["премиум", "семья", "бездорожье", "бездорожье_семья"]),
        ("drom.ru", "Genesis", "G80", ["премиум", "бизнес", "комфорт"]),

        # ====== avito.ru (40 объявлений) ======
        ("avito.ru", "Kia", "Rio", ["эконом", "город", "такси", "первый_авто", "семья_эконом"]),
        ("avito.ru", "Kia", "Ceed", ["город", "молодежь", "первый_авто", "молодежь_город"]),
        ("avito.ru", "Kia", "Sportage", ["семья", "дача", "путешествия", "универсальный"]),
        ("avito.ru", "Kia", "Optima", ["молодежь", "бизнес", "комфорт"]),
        ("avito.ru", "Kia", "Sorento", ["семья", "бездорожье", "путешествия", "бездорожье_семья"]),
        ("avito.ru", "Hyundai", "Solaris", ["эконом", "город", "такси", "первый_авто", "семья_эконом"]),
        ("avito.ru", "Hyundai", "Creta", ["дача", "город_дача", "семья", "универсальный"]),
        ("avito.ru", "Hyundai", "Tucson", ["семья", "дача", "путешествия", "дача_бездорожье"]),
        ("avito.ru", "Hyundai", "Santa Fe", ["семья", "бездорожье", "комфорт", "бездорожье_семья"]),
        ("avito.ru", "Hyundai", "Elantra", ["город", "молодежь", "первый_авто", "молодежь_город"]),
        ("avito.ru", "Volkswagen", "Jetta", ["город", "семья", "комфорт"]),
        ("avito.ru", "Volkswagen", "Passat", ["семья", "бизнес", "путешествия", "семья_комфорт"]),
        ("avito.ru", "Volkswagen", "Touareg", ["бездорожье", "премиум", "семья", "бездорожье_семья"]),
        ("avito.ru", "Skoda", "Octavia", ["город", "семья", "такси", "первый_авто", "универсальный"]),
        ("avito.ru", "Skoda", "Rapid", ["эконом", "город", "такси", "семья_эконом"]),
        ("avito.ru", "Skoda", "Kodiaq", ["семья", "дача", "путешествия", "семья_комфорт", "универсальный"]),
        ("avito.ru", "Skoda", "Superb", ["семья", "бизнес", "комфорт"]),
        ("avito.ru", "Skoda", "Karoq", ["дача", "семья", "город_дача", "дача_бездорожье"]),
        ("avito.ru", "Ford", "Focus", ["город", "молодежь", "первый_авто", "молодежь_город"]),
        ("avito.ru", "Ford", "Mondeo", ["семья", "бизнес", "комфорт"]),
        ("avito.ru", "Ford", "Kuga", ["дача", "семья", "город_дача", "универсальный"]),
        ("avito.ru", "Ford", "Explorer", ["семья", "бездорожье", "путешествия", "бездорожье_семья"]),
        ("avito.ru", "Ford", "Fusion", ["молодежь", "город", "молодежь_город"]),
        ("avito.ru", "BMW", "M6", ["молодежь", "премиум", "спорт_комфорт"]),
        ("avito.ru", "BMW", "X5", ["бездорожье", "премиум", "семья", "бездорожье_семья"]),
        ("avito.ru", "Nissan", "Murano", ["семья", "комфорт", "путешествия"]),
        ("avito.ru", "Nissan", "Pathfinder", ["семья", "бездорожье", "путешествия", "бездорожье_семья"]),
        ("avito.ru", "Honda", "Pilot", ["семья", "бездорожье", "путешествия", "бездорожье_семья"]),
        ("avito.ru", "Mazda", "6", ["молодежь", "бизнес", "комфорт", "молодежь_город"]),
        ("avito.ru", "Mazda", "CX-9", ["семья", "премиум", "путешествия"]),
        ("avito.ru", "Subaru", "Legacy", ["город", "бездорожье", "комфорт", "дача_бездорожье"]),
        ("avito.ru", "Chevrolet", "Tahoe", ["семья", "бездорожье", "путешествия", "бездорожье_семья"]),
        ("avito.ru", "Renault", "Duster",
         ["бездорожье", "эконом", "дача", "город_эконом", "дача_бездорожье", "семья_эконом"]),
        ("avito.ru", "Renault", "Logan", ["эконом", "такси", "первый_авто", "город_эконом", "семья_эконом"]),
        ("avito.ru", "Peugeot", "3008", ["семья", "город_дача", "комфорт", "универсальный"]),
        ("avito.ru", "Citroen", "C5 Aircross", ["семья", "комфорт", "путешествия"]),
        ("avito.ru", "Opel", "Astra", ["город", "молодежь", "первый_авто", "молодежь_город"]),
        ("avito.ru", "Fiat", "500", ["город", "эконом", "молодежь", "город_эконом", "молодежь_город"]),
        ("avito.ru", "Mini", "Cooper", ["город", "молодежь", "премиум", "молодежь_город"]),
        ("avito.ru", "Alfa Romeo", "Giulia", ["молодежь", "премиум", "спорт_комфорт"]),
        ("avito.ru", "Jaguar", "F-Pace", ["премиум", "семья", "спорт_комфорт"]),
    ]

    added = 0
    for i, (src, brand, model, categories) in enumerate(raw):
        url = build_search_url(src, brand, model)
        db.add(Car(
            source=src, external_id=f"seed_{i}",
            title=f"{brand} {model}", brand=brand, model=model,
            year=2020, price=1500000, mileage=50000, region="",
            url=url, image_url="", description="",
            categories=json.dumps(categories, ensure_ascii=False),
        ))
        added += 1
    db.commit()
    return {"status": "ok", "added": added}


# =========================================================
# ========================= ФРОНТЕНД ======================
# =========================================================

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Купи Авто — 20 категорий подбора</title>
<style>
  :root{
    --green-900:#0d3b2e;--green-800:#145241;--green-700:#1a6b53;--green-600:#228b69;
    --green-100:#e8f5ef;--green-50:#f4faf7;--white:#fff;--text:#0f2a22;--muted:#5b7a6f;
    --shadow:0 4px 18px rgba(13,59,46,.08);--radius:14px;
  }
  [data-theme="dark"]{
    --green-900:#0a1f17;--green-800:#0d2b20;--green-700:#1a6b53;--green-600:#2fa87d;
    --green-100:#1e3a2f;--green-50:#0d1f17;--white:#161b22;--text:#e6edf3;--muted:#8b949e;
    --shadow:0 4px 18px rgba(0,0,0,.4);
  }
  [data-theme="dark"] header{background:linear-gradient(135deg,#0a1f17,#1a3a2e)}
  [data-theme="dark"] .nav-links a{color:#8b949e}
  [data-theme="dark"] .nav-links a:hover{color:#e6edf3}
  [data-theme="dark"] .category-btn{background:#21262d;border-color:#30363d}
  [data-theme="dark"] .category-btn:hover{border-color:#2fa87d;background:#161b22}
  [data-theme="dark"] .category-btn.active{background:#1e3a2f;border-color:#2fa87d}
  [data-theme="dark"] .category-btn .name{color:#e6edf3}
  [data-theme="dark"] a.car-card{background:#161b22;border-color:#30363d}
  [data-theme="dark"] a.car-card:hover{box-shadow:0 10px 28px rgba(0,0,0,.5)}
  [data-theme="dark"] .car-title{color:#e6edf3}
  [data-theme="dark"] .source-tag{background:#1e3a2f;color:#7dd9b0}
  [data-theme="dark"] .car-cat-tag{background:#1e3a2f;color:#7dd9b0}
  [data-theme="dark"] .car-go{background:#1a6b53}
  [data-theme="dark"] a.car-card:hover .car-go{background:#2fa87d}
  [data-theme="dark"] .media{background:linear-gradient(135deg,#1e3a2f,#0d1f17)}
  [data-theme="dark"] .media .ph{color:#2fa87d}
  [data-theme="dark"] .filters{background:#161b22;border-color:#30363d}
  [data-theme="dark"] .filters input,.filters select{background:#0d1117;border-color:#30363d;color:#e6edf3}
  [data-theme="dark"] .btn-secondary{background:#21262d;color:#e6edf3}
  [data-theme="dark"] .btn-secondary:hover{background:#30363d}
  [data-theme="dark"] footer{background:#0a1f17}
  [data-theme="dark"] .theme-toggle{background:#21262d;color:#e6edf3;border-color:#30363d}
  [data-theme="dark"] .theme-toggle:hover{background:#30363d}
  *{box-sizing:border-box;margin:0;padding:0}
  body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;background:var(--green-50);color:var(--text);line-height:1.5;transition:background .3s,color .3s}
  header{background:linear-gradient(135deg,var(--green-900),var(--green-700));color:var(--white);padding:28px 24px 60px;position:relative;transition:background .3s}
  .nav{max-width:1200px;margin:0 auto;display:flex;align-items:center;justify-content:space-between}
  .logo{display:flex;align-items:center;gap:12px;font-size:24px;font-weight:800}
  .logo-icon{width:42px;height:42px;border-radius:12px;background:var(--white);color:var(--green-800);display:flex;align-items:center;justify-content:center;font-size:22px}
  .nav-links{display:flex;gap:24px;font-size:14px;font-weight:500}
  .nav-links a{color:rgba(255,255,255,.85);text-decoration:none}
  .theme-toggle{
    position:absolute;top:28px;right:24px;
    width:42px;height:42px;border-radius:50%;
    background:rgba(255,255,255,.15);border:2px solid rgba(255,255,255,.3);
    color:#fff;font-size:20px;cursor:pointer;
    display:flex;align-items:center;justify-content:center;
    transition:all .3s;z-index:10;
  }
  .theme-toggle:hover{background:rgba(255,255,255,.25);transform:rotate(20deg)}
  .hero{max-width:1200px;margin:30px auto 0;text-align:center}
  .hero h1{font-size:44px;font-weight:800;margin-bottom:12px}
  .hero h1 span{color:#7dd9b0}
  .hero p{font-size:17px;opacity:.85;max-width:620px;margin:0 auto}
  .categories-wrap{max-width:1200px;margin:-40px auto 0;padding:0 24px}
  .categories{background:var(--white);border-radius:var(--radius);box-shadow:var(--shadow);padding:22px;display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:10px;transition:background .3s}
  .category-btn{padding:14px;border:2px solid var(--green-100);border-radius:10px;background:var(--white);cursor:pointer;transition:all .2s;text-align:center}
  .category-btn:hover{border-color:var(--green-600);transform:translateY(-2px);box-shadow:0 4px 12px rgba(34,139,105,.15)}
  .category-btn.active{border-color:var(--green-700);background:var(--green-100)}
  .category-btn .icon{font-size:28px;margin-bottom:6px}
  .category-btn .name{font-size:13px;font-weight:700;color:var(--green-900);margin-bottom:3px;line-height:1.2}
  .category-btn .desc{font-size:10px;color:var(--muted);line-height:1.2}
  .stats{max-width:1200px;margin:24px auto 0;padding:0 24px;display:flex;justify-content:space-between;flex-wrap:wrap;gap:12px}
  .stats-count{font-size:15px;color:var(--muted)}
  .stats-count b{color:var(--green-800)}
  .results{max-width:1200px;margin:20px auto 40px;padding:0 24px;display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:18px}
  a.car-card{background:var(--white);border-radius:var(--radius);overflow:hidden;box-shadow:var(--shadow);display:flex;flex-direction:column;transition:transform .2s,box-shadow .2s;border:1px solid var(--green-100);text-decoration:none;color:inherit}
  a.car-card:hover{transform:translateY(-4px);box-shadow:0 10px 28px rgba(13,59,46,.14)}
  .media{position:relative;height:160px;background:linear-gradient(135deg,var(--green-100),var(--green-50))}
  .media img{width:100%;height:160px;object-fit:cover;display:block}
  .media .ph{position:absolute;inset:0;display:none;align-items:center;justify-content:center;font-size:56px;color:var(--green-700)}
  .car-body{padding:14px;display:flex;flex-direction:column;flex:1}
  .source-tag{align-self:flex-start;font-size:10px;font-weight:600;background:var(--green-100);color:var(--green-800);padding:3px 8px;border-radius:12px;margin-bottom:8px;text-transform:uppercase;letter-spacing:.5px}
  .car-title{font-size:17px;font-weight:700;color:var(--green-900);margin-bottom:10px;min-height:40px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
  .car-categories{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:12px}
  .car-cat-tag{font-size:11px;font-weight:600;color:var(--green-700);padding:5px 8px;background:var(--green-100);border-radius:6px}
  .car-go{margin-top:auto;text-align:center;padding:9px;background:var(--green-800);color:var(--white);border-radius:8px;font-weight:600;font-size:13px;transition:background .2s}
  a.car-card:hover .car-go{background:var(--green-900)}
  .empty,.loader{grid-column:1/-1;text-align:center;padding:50px 20px;color:var(--muted);font-size:16px}
  .loader{display:none}
  .loader.active{display:block}
  .spinner{width:40px;height:40px;margin:0 auto 14px;border:4px solid var(--green-100);border-top-color:var(--green-700);border-radius:50%;animation:spin 1s linear infinite}
  @keyframes spin{to{transform:rotate(360deg)}}
  .hint{display:flex;flex-direction:column;gap:12px;align-items:center}
  .hint .row{display:flex;gap:10px;flex-wrap:wrap;justify-content:center}
  .hint button{padding:10px 18px;border:none;border-radius:10px;font-weight:600;cursor:pointer}
  .hint .b1{background:var(--green-700);color:#fff}
  .hint .b2{background:var(--green-100);color:var(--green-900)}
  footer{background:var(--green-900);color:rgba(255,255,255,.7);padding:30px 24px;text-align:center;font-size:13px;transition:background .3s}
  footer b{color:var(--white)}
  @media(max-width:600px){.hero h1{font-size:30px}.nav-links{display:none}.categories{grid-template-columns:repeat(2,1fr)}.theme-toggle{top:20px;right:16px;width:36px;height:36px;font-size:18px}}
</style>
</head>
<body>
<header>
  <div class="nav">
    <div class="logo"><div class="logo-icon">🚗</div><div>Купи Авто</div></div>
    <nav class="nav-links"><a href="#">Каталог</a><a href="#">Как купить</a><a href="#">Контакты</a></nav>
  </div>
  <button class="theme-toggle" id="themeToggle" title="Сменить тему">🌙</button>
  <div class="hero">
    <h1>Подбор авто <span>по назначению</span></h1>
    <p>20 категорий с пересечениями — выберите, для чего вам автомобиль</p>
  </div>
</header>

<div class="categories-wrap">
  <div class="categories" id="categories"></div>
</div>

<div class="stats">
  <div class="stats-count">Найдено: <b id="totalCount">0</b> объявлений</div>
  <div class="stats-count">Категория: <b id="currentCategory">Все</b></div>
</div>

<div class="results" id="results">
  <div class="loader active" id="loader"><div class="spinner"></div>Загружаем...</div>
</div>

<footer>© 2026 <b>Купи Авто</b> — 20 категорий подбора автомобилей.</footer>

<script>
const API="/api";
let currentCategory = null;

// Переключение темы
const themeToggle=document.getElementById("themeToggle");
const savedTheme=localStorage.getItem("theme")||"light";
document.documentElement.setAttribute("data-theme",savedTheme);
themeToggle.textContent=savedTheme==="dark"?"☀️":"🌙";
themeToggle.addEventListener("click",()=>{
  const current=document.documentElement.getAttribute("data-theme");
  const next=current==="dark"?"light":"dark";
  document.documentElement.setAttribute("data-theme",next);
  localStorage.setItem("theme",next);
  themeToggle.textContent=next==="dark"?"☀️":"🌙";
});

async function loadCategories(){
  try{
    const r=await fetch(`${API}/categories`);
    const categories=await r.json();
    const container=document.getElementById("categories");
    container.innerHTML="";
    categories.forEach(cat=>{
      const btn=document.createElement("button");
      btn.className="category-btn";
      const icon=cat.name.split(" ")[0];
      const name=cat.name.split(" ").slice(1).join(" ");
      btn.innerHTML=`<div class="icon">${icon}</div><div class="name">${name}</div><div class="desc">${cat.description}</div>`;
      btn.onclick=()=>selectCategory(cat.id,btn);
      container.appendChild(btn);
    });
  }catch(e){console.error(e)}
}

function selectCategory(catId,btn){
  currentCategory=catId;
  document.querySelectorAll(".category-btn").forEach(b=>b.classList.remove("active"));
  btn.classList.add("active");
  document.getElementById("currentCategory").textContent=btn.querySelector(".name").textContent;
  searchCars();
}

async function searchCars(){
  const loader=document.getElementById("loader");
  const results=document.getElementById("results");
  loader.classList.add("active");results.innerHTML="";results.appendChild(loader);
  const p=new URLSearchParams();
  if(currentCategory)p.append("category",currentCategory);
  try{
    const r=await fetch(`${API}/cars?${p.toString()}`);
    const data=await r.json();
    document.getElementById("totalCount").textContent=data.total;
    if(!data.items.length){showEmpty()}
    else{data.items.forEach(renderCar)}
  }catch(e){
    const er=document.createElement("div");er.className="empty";er.textContent="Ошибка: "+e.message;results.appendChild(er)
  }finally{loader.classList.remove("active")}
}

function showEmpty(){
  const results=document.getElementById("results");
  const e=document.createElement("div");e.className="empty";
  e.innerHTML=`<div class="hint"><div>🔍 В этой категории пока нет объявлений.</div><div class="row"><button class="b1" onclick="triggerParse()">🔄 Запустить парсинг</button><button class="b2" onclick="loadDemo()">📦 Загрузить демо</button></div></div>`;
  results.appendChild(e)
}

function renderCar(c){
  const results=document.getElementById("results");
  const card=document.createElement("a");card.className="car-card";card.href=c.url||"#";card.target="_blank";card.rel="noopener";
  const media=c.image_url?`<div class="media"><img src="${c.image_url}" alt="" onerror="this.style.display='none';this.nextElementSibling.style.display='flex'"><div class="ph">🚘</div></div>`:`<div class="media"><div class="ph" style="display:flex">🚘</div></div>`;
  const catIcons={"дача":"🏡","город":"🏙","молодежь":"🏎","семья":"👨‍👩‍👧‍👦","бездорожье":"🏔","эконом":"⛽","премиум":"💎","такси":"🚕","путешествия":"✈️","первый_авто":"🎓","бизнес":"💼","спорт_комфорт":"🏎✨","универсальный":"🌟","город_дача":"🏙🏡","семья_эконом":"👨‍👩‍👧‍👦⛽","молодежь_город":"🏎🏙","бездорожье_семья":"🏔👨‍👩‍👧‍👦","дача_бездорожье":"🏡🏔","город_эконом":"🏙⛽","семья_комфорт":"👨‍👩‍👧‍👦✨"};
  const catNames={"дача":"Для дачи","город":"Для города","молодежь":"Для молодежи","семья":"Для семьи","бездорожье":"Для бездорожья","эконом":"Экономичный","премиум":"Премиум","такси":"Для такси","путешествия":"Для путешествий","первый_авто":"Первый авто","бизнес":"Для бизнеса","спорт_комфорт":"Спорт+Комфорт","универсальный":"Универсальный","город_дача":"Город+Дача","семья_эконом":"Семья+Эконом","молодежь_город":"Молодежь+Город","бездорожье_семья":"Бездорожье+Семья","дача_бездорожье":"Дача+Бездорожье","город_эконом":"Город+Эконом","семья_комфорт":"Семья+Комфорт"};
  const catsHtml=(c.categories||[]).map(cat=>{
    const icon=catIcons[cat]||"🚗";
    const name=catNames[cat]||cat;
    return `<span class="car-cat-tag">${icon} ${name}</span>`;
  }).join("");
  card.innerHTML=`${media}<div class="car-body"><span class="source-tag">${c.source}</span><div class="car-title">${c.title||"Без названия"}</div><div class="car-categories">${catsHtml}</div><div class="car-go">Открыть на ${c.source} →</div></div>`;
  results.appendChild(card);
}

async function triggerParse(){
  const loader=document.getElementById("loader");loader.classList.add("active");
  try{
    await fetch(`${API}/parse`,{method:"POST"});
    let tries=0;
    const pollTimer=setInterval(async()=>{
      tries++;
      const r=await fetch(`${API}/cars?limit=1`);
      const d=await r.json();
      if(d.total>0||tries>36){clearInterval(pollTimer);await searchCars()}
    },5000);
  }catch(e){alert("Ошибка: "+e.message);loader.classList.remove("active")}
}

async function loadDemo(){
  try{await fetch(`${API}/seed`);await searchCars()}catch(e){alert("Ошибка: "+e.message)}
}

loadCategories();
searchCars();
</script>
</body>
</html>"""


@app.get("/", response_class=HTMLResponse)
def index():
    return HTML_PAGE


if __name__ == "__main__":
    import uvicorn
    import os
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run("projectavto:app", host="0.0.0.0", port=port, reload=False)