"""Two SYNTHETIC demo shops with PC components, for the PC builder (app/catalog/pc.py).

What is real and what is not:
 * processors and graphics chips are real models; their socket, cores/threads, TDP / maximum power, memory type,
   integrated graphics, the box cooler, the board power of the graphics card and the PSU the chip vendor recommends
   are taken from the AMD / Intel / NVIDIA specifications;
 * motherboards, memory kits, graphics card editions (length), PSUs, cases, coolers and SSDs are fictional demo brands
   («Схема», «Импульс», «Вектор», «Ток», «Каркас», «Бриз», «Диск»): their parameters are defined by this feed;
 * all prices are conditional («цены условные»), as in every Prilavok demo shop.
Run: python demo_feeds/generate_pc.py  → kompmaster.yml, cifrosklad.yml
"""
from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).parent
CATS = {"cpu": (1, "Процессоры"), "mb": (2, "Материнские платы"), "ram": (3, "Оперативная память"), "gpu": (4, "Видеокарты"),
        "psu": (5, "Блоки питания"), "case": (6, "Корпуса"), "cool": (7, "Кулеры для процессора"), "ssd": (8, "SSD-накопители")}


def cpu(oid: str, name: str, socket: str, cores: int, threads: int, base: str, boost: str, tdp: int, max_w: int | None,
        mem: str, igpu: str, cooler: str, desc: str) -> tuple:
    p = {"Сокет": socket, "Ядер": str(cores), "Потоков": str(threads), "Базовая частота": base, "Макс. частота": boost,
         "TDP": f"{tdp} Вт", "Тип памяти": mem, "Встроенная графика": igpu, "Кулер в комплекте": cooler}
    if max_w:
        p["Макс. мощность"] = f"{max_w} Вт"
    return (oid, name, "cpu", name.split()[1], p, desc)


ITEMS = [
    cpu("cpu-5600", "Процессор AMD Ryzen 5 5600 BOX", "AM4", 6, 12, "3.5 ГГц", "4.4 ГГц", 65, None, "DDR4", "нет", "есть",
        "6 ядер Zen 3, без встроенной графики: нужна видеокарта."),
    cpu("cpu-5700x", "Процессор AMD Ryzen 7 5700X OEM", "AM4", 8, 16, "3.4 ГГц", "4.6 ГГц", 65, None, "DDR4", "нет", "нет",
        "8 ядер Zen 3, кулер не входит в комплект."),
    cpu("cpu-7600", "Процессор AMD Ryzen 5 7600 BOX", "AM5", 6, 12, "3.8 ГГц", "5.1 ГГц", 65, None, "DDR5", "есть", "есть",
        "6 ядер Zen 4, платформа AM5, только DDR5."),
    cpu("cpu-7700", "Процессор AMD Ryzen 7 7700 BOX", "AM5", 8, 16, "3.8 ГГц", "5.3 ГГц", 65, None, "DDR5", "есть", "есть",
        "8 ядер Zen 4, кулер в комплекте."),
    cpu("cpu-7800x3d", "Процессор AMD Ryzen 7 7800X3D OEM", "AM5", 8, 16, "4.2 ГГц", "5.0 ГГц", 120, None, "DDR5", "есть", "нет",
        "8 ядер с 3D V-Cache, игровой процессор. Кулер не входит в комплект."),
    cpu("cpu-12400f", "Процессор Intel Core i5-12400F BOX", "LGA1700", 6, 12, "2.5 ГГц", "4.4 ГГц", 65, 117, "DDR4, DDR5", "нет", "есть",
        "6 производительных ядер, работает с DDR4 и DDR5. Без встроенной графики."),
    cpu("cpu-13400f", "Процессор Intel Core i5-13400F OEM", "LGA1700", 10, 16, "2.5 ГГц", "4.6 ГГц", 65, 148, "DDR4, DDR5", "нет", "нет",
        "6 производительных и 4 энергоэффективных ядра. Без встроенной графики, кулер не входит."),
    cpu("cpu-14700k", "Процессор Intel Core i7-14700K OEM", "LGA1700", 20, 28, "3.4 ГГц", "5.6 ГГц", 125, 253, "DDR4, DDR5", "есть", "нет",
        "8 производительных и 12 энергоэффективных ядер, разблокированный множитель."),

    ("mb-a520", "Материнская плата Схема A520M-D4 (демо)", "mb", "Схема",
     {"Сокет": "AM4", "Чипсет": "A520", "Форм-фактор": "mATX", "Тип памяти": "DDR4", "Слотов памяти": "2",
      "Макс. объём памяти": "64 ГБ", "Слотов M.2": "1", "Wi-Fi": "нет"}, "Простая плата для Ryzen на AM4."),
    ("mb-b550", "Материнская плата Схема B550-Pro (демо)", "mb", "Схема",
     {"Сокет": "AM4", "Чипсет": "B550", "Форм-фактор": "ATX", "Тип памяти": "DDR4", "Слотов памяти": "4",
      "Макс. объём памяти": "128 ГБ", "Слотов M.2": "2", "Wi-Fi": "нет"}, "Плата ATX для AM4, PCIe 4.0."),
    ("mb-b650m", "Материнская плата Схема B650M (демо)", "mb", "Схема",
     {"Сокет": "AM5", "Чипсет": "B650", "Форм-фактор": "mATX", "Тип памяти": "DDR5", "Слотов памяти": "4",
      "Макс. объём памяти": "192 ГБ", "Слотов M.2": "2", "Wi-Fi": "нет"}, "Компактная плата для AM5."),
    ("mb-b650", "Материнская плата Схема B650-Pro WiFi (демо)", "mb", "Схема",
     {"Сокет": "AM5", "Чипсет": "B650", "Форм-фактор": "ATX", "Тип памяти": "DDR5", "Слотов памяти": "4",
      "Макс. объём памяти": "192 ГБ", "Слотов M.2": "3", "Wi-Fi": "есть"}, "ATX для AM5 с Wi-Fi."),
    ("mb-b760d4", "Материнская плата Схема B760M-D4 (демо)", "mb", "Схема",
     {"Сокет": "LGA1700", "Чипсет": "B760", "Форм-фактор": "mATX", "Тип памяти": "DDR4", "Слотов памяти": "4",
      "Макс. объём памяти": "128 ГБ", "Слотов M.2": "2", "Wi-Fi": "нет"}, "Плата для Intel 12–14 поколений с памятью DDR4."),
    ("mb-z790", "Материнская плата Схема Z790-Pro WiFi (демо)", "mb", "Схема",
     {"Сокет": "LGA1700", "Чипсет": "Z790", "Форм-фактор": "ATX", "Тип памяти": "DDR5", "Слотов памяти": "4",
      "Макс. объём памяти": "192 ГБ", "Слотов M.2": "4", "Wi-Fi": "есть"}, "Плата для разгона процессоров K-серии, DDR5."),

    ("ram-d4-16", "Оперативная память Импульс DDR4 16 ГБ (2×8 ГБ) 3200 МГц (демо)", "ram", "Импульс",
     {"Тип памяти": "DDR4", "Объём": "16 ГБ", "Модулей": "2", "Частота": "3200 МГц"}, "Комплект из двух модулей."),
    ("ram-d4-32", "Оперативная память Импульс DDR4 32 ГБ (2×16 ГБ) 3600 МГц (демо)", "ram", "Импульс",
     {"Тип памяти": "DDR4", "Объём": "32 ГБ", "Модулей": "2", "Частота": "3600 МГц"}, "Комплект из двух модулей."),
    ("ram-d5-16", "Оперативная память Импульс DDR5 16 ГБ (2×8 ГБ) 5600 МГц (демо)", "ram", "Импульс",
     {"Тип памяти": "DDR5", "Объём": "16 ГБ", "Модулей": "2", "Частота": "5600 МГц"}, "Комплект из двух модулей."),
    ("ram-d5-32", "Оперативная память Импульс DDR5 32 ГБ (2×16 ГБ) 6000 МГц (демо)", "ram", "Импульс",
     {"Тип памяти": "DDR5", "Объём": "32 ГБ", "Модулей": "2", "Частота": "6000 МГц"}, "Комплект из двух модулей."),
    ("ram-d5-64", "Оперативная память Импульс DDR5 64 ГБ (2×32 ГБ) 6000 МГц (демо)", "ram", "Импульс",
     {"Тип памяти": "DDR5", "Объём": "64 ГБ", "Модулей": "2", "Частота": "6000 МГц"}, "Для монтажа и 3D."),

    ("gpu-4060", "Видеокарта Вектор GeForce RTX 4060 8 ГБ (демо)", "gpu", "Вектор",
     {"Графический процессор": "NVIDIA GeForce RTX 4060", "Видеопамять": "8 ГБ GDDR6", "Потребление": "115 Вт",
      "Рекомендуемый БП": "550 Вт", "Длина": "245 мм"}, "Два вентилятора."),
    ("gpu-4060ti", "Видеокарта Вектор GeForce RTX 4060 Ti 8 ГБ (демо)", "gpu", "Вектор",
     {"Графический процессор": "NVIDIA GeForce RTX 4060 Ti", "Видеопамять": "8 ГБ GDDR6", "Потребление": "160 Вт",
      "Рекомендуемый БП": "550 Вт", "Длина": "252 мм"}, "Два вентилятора."),
    ("gpu-4070s", "Видеокарта Вектор GeForce RTX 4070 SUPER 12 ГБ (демо)", "gpu", "Вектор",
     {"Графический процессор": "NVIDIA GeForce RTX 4070 SUPER", "Видеопамять": "12 ГБ GDDR6X", "Потребление": "220 Вт",
      "Рекомендуемый БП": "650 Вт", "Длина": "305 мм"}, "Три вентилятора."),
    ("gpu-4070tis", "Видеокарта Вектор GeForce RTX 4070 Ti SUPER 16 ГБ (демо)", "gpu", "Вектор",
     {"Графический процессор": "NVIDIA GeForce RTX 4070 Ti SUPER", "Видеопамять": "16 ГБ GDDR6X", "Потребление": "285 Вт",
      "Рекомендуемый БП": "700 Вт", "Длина": "336 мм"}, "Три вентилятора."),
    ("gpu-7600", "Видеокарта Вектор Radeon RX 7600 8 ГБ (демо)", "gpu", "Вектор",
     {"Графический процессор": "AMD Radeon RX 7600", "Видеопамять": "8 ГБ GDDR6", "Потребление": "165 Вт",
      "Рекомендуемый БП": "550 Вт", "Длина": "250 мм"}, "Два вентилятора."),
    ("gpu-7800xt", "Видеокарта Вектор Radeon RX 7800 XT 16 ГБ (демо)", "gpu", "Вектор",
     {"Графический процессор": "AMD Radeon RX 7800 XT", "Видеопамять": "16 ГБ GDDR6", "Потребление": "263 Вт",
      "Рекомендуемый БП": "700 Вт", "Длина": "322 мм"}, "Три вентилятора."),

    ("psu-550", "Блок питания Ток 550W 80+ Bronze (демо)", "psu", "Ток", {"Мощность": "550 Вт", "Сертификат": "80+ Bronze"}, ""),
    ("psu-650", "Блок питания Ток 650W 80+ Gold (демо)", "psu", "Ток", {"Мощность": "650 Вт", "Сертификат": "80+ Gold"}, ""),
    ("psu-750", "Блок питания Ток 750W 80+ Gold (демо)", "psu", "Ток", {"Мощность": "750 Вт", "Сертификат": "80+ Gold"}, ""),
    ("psu-850", "Блок питания Ток 850W 80+ Gold (демо)", "psu", "Ток", {"Мощность": "850 Вт", "Сертификат": "80+ Gold"}, ""),

    ("case-m", "Корпус Каркас M (демо)", "case", "Каркас",
     {"Форм-факторы плат": "mATX, Mini-ITX", "Макс. длина видеокарты": "300 мм", "Макс. высота кулера": "150 мм"}, "Компактный."),
    ("case-a", "Корпус Каркас A (демо)", "case", "Каркас",
     {"Форм-факторы плат": "ATX, mATX, Mini-ITX", "Макс. длина видеокарты": "360 мм", "Макс. высота кулера": "165 мм"}, "Средняя башня."),
    ("case-xl", "Корпус Каркас XL (демо)", "case", "Каркас",
     {"Форм-факторы плат": "E-ATX, ATX, mATX, Mini-ITX", "Макс. длина видеокарты": "400 мм", "Макс. высота кулера": "175 мм"}, "Большая башня."),

    ("cool-s", "Кулер для процессора Бриз 120 (демо)", "cool", "Бриз",
     {"Сокеты": "AM4, AM5, LGA1700", "Высота": "135 мм", "Рассеиваемая мощность": "150 Вт"}, "Башня, 1 вентилятор."),
    ("cool-t", "Кулер для процессора Бриз Tower 2 (демо)", "cool", "Бриз",
     {"Сокеты": "AM4, AM5, LGA1700", "Высота": "158 мм", "Рассеиваемая мощность": "250 Вт"}, "Двухбашенный, 2 вентилятора."),

    ("ssd-500", "SSD-накопитель Диск 500 ГБ M.2 NVMe (демо)", "ssd", "Диск", {"Объём": "500 ГБ", "Интерфейс": "M.2 NVMe", "Скорость чтения": "3500 МБ/с"}, ""),
    ("ssd-1t", "SSD-накопитель Диск 1 ТБ M.2 NVMe (демо)", "ssd", "Диск", {"Объём": "1 ТБ", "Интерфейс": "M.2 NVMe", "Скорость чтения": "5000 МБ/с"}, ""),
    ("ssd-2t", "SSD-накопитель Диск 2 ТБ M.2 NVMe (демо)", "ssd", "Диск", {"Объём": "2 ТБ", "Интерфейс": "M.2 NVMe", "Скорость чтения": "7000 МБ/с"}, ""),
]

# conditional prices, ₽: (price, oldprice or None, available)
KOMP = {"cpu-5600": (8990, None, 1), "cpu-5700x": (12490, None, 1), "cpu-7600": (17990, 19490, 1), "cpu-7700": (24990, None, 1),
        "cpu-7800x3d": (39990, None, 1), "cpu-12400f": (10490, None, 1), "cpu-13400f": (15490, None, 1), "cpu-14700k": (38990, None, 1),
        "mb-a520": (5490, None, 1), "mb-b550": (10990, None, 1), "mb-b650m": (12990, None, 1), "mb-b650": (17990, None, 1),
        "mb-b760d4": (10490, None, 1), "mb-z790": (24990, None, 1),
        "ram-d4-16": (3290, None, 1), "ram-d4-32": (6490, None, 1), "ram-d5-16": (4490, None, 1), "ram-d5-32": (8490, 9490, 1),
        "ram-d5-64": (16990, None, 1),
        "gpu-4060": (31990, None, 1), "gpu-4060ti": (39990, None, 1), "gpu-4070s": (62990, None, 1), "gpu-4070tis": (84990, None, 1),
        "gpu-7600": (28990, None, 1), "gpu-7800xt": (54990, 57990, 1),
        "psu-550": (4990, None, 1), "psu-650": (7490, None, 1), "psu-750": (8990, None, 1), "psu-850": (10990, None, 1),
        "case-m": (3990, None, 1), "case-a": (5990, None, 1), "case-xl": (9990, None, 1),
        "cool-s": (1990, None, 1), "cool-t": (4490, None, 1),
        "ssd-500": (3990, None, 1), "ssd-1t": (6490, None, 1), "ssd-2t": (12490, None, 1)}
SKLAD = {"cpu-5600": (8490, None, 1), "cpu-7600": (18490, None, 1), "cpu-7800x3d": (38490, 41990, 1), "cpu-12400f": (10990, None, 1),
         "cpu-13400f": (14990, None, 1), "mb-b550": (10490, None, 1), "mb-b650m": (13490, None, 1), "mb-b760d4": (9990, None, 1),
         "ram-d4-16": (3490, None, 1), "ram-d4-32": (6290, None, 1), "ram-d5-32": (8990, None, 1),
         "gpu-4060": (30990, 32990, 1), "gpu-4060ti": (40990, None, 0), "gpu-4070s": (61990, None, 1), "gpu-7800xt": (55990, None, 1),
         "psu-550": (5290, None, 1), "psu-650": (6990, None, 1), "psu-750": (9490, None, 1),
         "case-m": (3790, None, 1), "case-a": (6290, None, 1), "cool-s": (1890, None, 1), "cool-t": (4290, None, 1),
         "ssd-500": (3790, None, 1), "ssd-1t": (6290, None, 1)}
SHOPS = {
    "kompmaster.yml": ("КомпМастер (демо)", '<delivery-options><option cost="490" days="1-2"/></delivery-options>'
                       '<pickup-options><option cost="0" days="1"/></pickup-options>', KOMP),
    "cifrosklad.yml": ("Цифровой Склад (демо)", '<delivery-options><option cost="0" days="2-4"/></delivery-options>', SKLAD),
}


def offer(item: tuple, price: int, old: int | None, available: int) -> str:
    oid, name, kind, vendor, params, desc = item
    ps = "".join(f'<param name="{escape(k)}">{escape(v)}</param>' for k, v in params.items())
    return (f'<offer id="{oid}" available="{"true" if available else "false"}"><name>{escape(name)}</name>'
            f"<price>{price}</price>" + (f"<oldprice>{old}</oldprice>" if old else "")
            + f"<currencyId>RUB</currencyId><categoryId>{CATS[kind][0]}</categoryId><vendor>{escape(vendor)}</vendor>"
            f"<description>{escape(desc)}</description>{ps}</offer>")


def main() -> None:
    by_id = {i[0]: i for i in ITEMS}
    cats = "".join(f'<category id="{cid}">{escape(n)}</category>' for cid, n in CATS.values())
    for fn, (name, terms, prices) in SHOPS.items():
        offers = "".join(offer(by_id[oid], p, old, av) for oid, (p, old, av) in prices.items())
        xml = (f'<?xml version="1.0" encoding="UTF-8"?><yml_catalog date="2026-12-12 12:00"><shop><name>{escape(name)}</name>'
               f'<company>{escape(name)} — вымышленный демо-магазин, цены условные</company><url>https://counter.techgems.ru</url>'
               f'<currencies><currency id="RUB" rate="1"/></currencies><categories>{cats}</categories>'
               f"{terms}<offers>{offers}</offers></shop></yml_catalog>")
        (HERE / fn).write_text(xml, encoding="utf-8", newline="\n")
        print(fn, len(prices))


if __name__ == "__main__":
    main()
