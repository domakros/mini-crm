import json
import os
import sqlite3
import threading
import urllib.error
import urllib.request
from datetime import datetime
from flask import Flask, Response, jsonify, request

# ==============================================================================
# КОНФІГУРАЦІЯ TELEGRAM BOT API
# ==============================================================================
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

# ==============================================================================
# НАЛАШТУВАННЯ ДОДАТКУ ТА БАЗИ ДАНИХ
# ==============================================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "crm.db")

STATUSES = [
    "Нова заявка",
    "В роботі",
    "Виставлено рахунок",
    "Успішно",
]

app = Flask(__name__)


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def init_db():
    with get_db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                phone TEXT NOT NULL,
                budget REAL NOT NULL DEFAULT 0,
                source TEXT NOT NULL DEFAULT 'Інше',
                status TEXT NOT NULL DEFAULT 'Нова заявка',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lead_id INTEGER NOT NULL,
                text TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (lead_id) REFERENCES leads (id) ON DELETE CASCADE
            )
            """
        )

        count = conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
        if count == 0:
            seed_leads = [
                (
                    "Олександр Коваленко",
                    "+380 67 412 88 15",
                    18500,
                    "Instagram",
                    "Нова заявка",
                    "2026-12-08 10:15",
                ),
                (
                    "Марина Шевченко",
                    "+380 50 923 44 10",
                    32000,
                    "Сайт",
                    "Нова заявка",
                    "2026-12-08 14:40",
                ),
                (
                    "Дмитро Бондаренко",
                    "+380 93 771 20 09",
                    45000,
                    "Рекомендація",
                    "В роботі",
                    "2026-12-07 11:20",
                ),
                (
                    "Ірина Мельник",
                    "+380 68 335 19 82",
                    14200,
                    "Telegram",
                    "В роботі",
                    "2026-12-07 16:05",
                ),
                (
                    "Андрій Ткаченко",
                    "+380 97 508 61 33",
                    64000,
                    "Google Ads",
                    "Виставлено рахунок",
                    "2026-12-06 09:50",
                ),
                (
                    "Олена Савченко",
                    "+380 66 219 73 45",
                    27500,
                    "Instagram",
                    "Виставлено рахунок",
                    "2026-12-06 18:10",
                ),
                (
                    "Віталій Поліщук",
                    "+380 95 840 12 77",
                    52000,
                    "Сайт",
                    "Успішно",
                    "2026-12-05 13:30",
                ),
                (
                    "Наталія Кравчук",
                    "+380 63 194 55 28",
                    21000,
                    "Рекомендація",
                    "Успішно",
                    "2026-12-04 15:45",
                ),
            ]
            conn.executemany(
                """
                INSERT INTO leads (name, phone, budget, source, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                seed_leads,
            )

            seed_notes = [
                (
                    1,
                    "Клієнт залишив запит у Direct, цікавить запуск під ключ до кінця місяця.",
                    "2026-12-08 10:22",
                ),
                (
                    3,
                    "Провели короткий дзвінок, узгодили технічне завдання. Готуємо кошторис.",
                    "2026-12-07 15:10",
                ),
                (
                    5,
                    "Відправили рахунок на ФОП у Telegram. Очікуємо оплату до п'ятниці.",
                    "2026-12-06 12:00",
                ),
                (
                    7,
                    "Оплата надійшла в повному обсязі, проєкт передано в роботу.",
                    "2026-12-05 17:05",
                ),
            ]
            conn.executemany(
                """
                INSERT INTO notes (lead_id, text, created_at)
                VALUES (?, ?, ?)
                """,
                seed_notes,
            )
        conn.commit()


# ==============================================================================
# ВАЛІДАЦІЯ ТА TELEGRAM-СПОВІЩЕННЯ (ЧИСТИЙ PYTHON + URLLIB)
# ==============================================================================
def format_uah(amount):
    try:
        value = float(amount)
    except (TypeError, ValueError):
        value = 0.0
    if value.is_integer():
        return f"{int(value):,}".replace(",", " ") + " грн"
    return f"{value:,.2f}".replace(",", " ") + " грн"


def validate_lead_payload(data, partial=False):
    if not isinstance(data, dict):
        return None, "Очікується JSON-об'єкт."

    cleaned = {}

    if not partial or "name" in data:
        name = str(data.get("name", "")).strip()
        if not name:
            return None, "Поле «Ім'я клієнта» є обов'язковим."
        if len(name) > 120:
            return None, "Ім'я клієнта занадто довге (макс. 120 символів)."
        cleaned["name"] = name

    if not partial or "phone" in data:
        phone = str(data.get("phone", "")).strip()
        if not phone:
            return None, "Поле «Телефон» є обов'язковим."
        if len(phone) > 40:
            return None, "Номер телефону занадто довгий."
        cleaned["phone"] = phone

    if not partial or "budget" in data:
        raw_budget = data.get("budget", 0)
        if raw_budget == "" or raw_budget is None:
            budget = 0.0
        else:
            try:
                budget = float(raw_budget)
            except (TypeError, ValueError):
                return None, "Бюджет має бути числом."
        if budget < 0:
            return None, "Бюджет не може бути від'ємним."
        cleaned["budget"] = round(budget, 2)

    if not partial or "source" in data:
        source = str(data.get("source", "Інше")).strip() or "Інше"
        cleaned["source"] = source[:60]

    if not partial or "status" in data:
        status = str(data.get("status", "Нова заявка")).strip()
        if status not in STATUSES:
            return None, f"Некоректний статус. Доступні: {', '.join(STATUSES)}."
        cleaned["status"] = status

    return cleaned, None


def _send_telegram_worker(token, chat_id, text):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps(
        {
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": True,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read()
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
        print(f"[Telegram] Помилка відправки сповіщення: {exc}")


def trigger_telegram_notification(event_type, lead):
    if event_type == "created":
        text = (
            "🆕 Нова заявка в CRM\n"
            f"👤 Клієнт: {lead['name']}\n"
            f"📞 Телефон: {lead['phone']}\n"
            f"💰 Бюджет: {format_uah(lead['budget'])}\n"
            f"📣 Джерело: {lead['source']}\n"
            f"📌 Статус: {lead['status']}"
        )
    else:
        text = (
            "🎉 Угода успішно закрита!\n"
            f"👤 Клієнт: {lead['name']}\n"
            f"📞 Телефон: {lead['phone']}\n"
            f"💰 Сума угоди: {format_uah(lead['budget'])}\n"
            f"📣 Джерело: {lead['source']}"
        )

    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return {"demo_tg": True, "tg_message": text}

    thread = threading.Thread(
        target=_send_telegram_worker,
        args=(TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, text),
        daemon=True,
    )
    thread.start()
    return {"demo_tg": False, "tg_message": text}


def serialize_lead(row):
    item = dict(row)
    if "notes_count" not in item:
        item["notes_count"] = 0
    return item


# ==============================================================================
# HTML + CSS + VANILLA JS (ОДИН ФАЙЛ, БЕЗ ФРЕЙМВОРКІВ)
# ==============================================================================
HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="uk" data-theme="light">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
  <title>Міні-CRM — Воронка продажів</title>
  <style>
    :root {
      --bg: #f4f6f9;
      --surface: #ffffff;
      --surface-alt: #f8fafc;
      --border: #e2e8f0;
      --border-strong: #cbd5e1;
      --text: #0f172a;
      --text-muted: #64748b;
      --primary: #2563eb;
      --primary-hover: #1d4ed8;
      --primary-soft: rgba(37, 99, 235, 0.1);
      --danger: #dc2626;
      --danger-soft: rgba(220, 38, 38, 0.1);
      --success: #16a34a;
      --success-soft: rgba(22, 163, 74, 0.12);
      --warning: #d97706;
      --info: #0284c7;
      --purple: #7c3aed;
      --tg-blue: #229ed9;
      --shadow-sm: 0 1px 2px rgba(15, 23, 42, 0.05);
      --shadow-md: 0 8px 24px rgba(15, 23, 42, 0.08);
      --shadow-lg: 0 20px 50px rgba(15, 23, 42, 0.18);
      --radius: 12px;
      --radius-sm: 8px;
      --transition: 0.18s ease;
    }

    [data-theme="dark"] {
      --bg: #0b1120;
      --surface: #111827;
      --surface-alt: #172033;
      --border: #1f2937;
      --border-strong: #334155;
      --text: #f1f5f9;
      --text-muted: #94a3b8;
      --primary: #3b82f6;
      --primary-hover: #2563eb;
      --primary-soft: rgba(59, 130, 246, 0.16);
      --danger: #ef4444;
      --danger-soft: rgba(239, 68, 68, 0.16);
      --success: #22c55e;
      --success-soft: rgba(34, 197, 94, 0.16);
      --warning: #f59e0b;
      --info: #38bdf8;
      --purple: #a78bfa;
      --shadow-sm: 0 1px 2px rgba(0, 0, 0, 0.25);
      --shadow-md: 0 8px 24px rgba(0, 0, 0, 0.35);
      --shadow-lg: 0 20px 50px rgba(0, 0, 0, 0.55);
    }

    * {
      box-sizing: border-box;
      margin: 0;
      padding: 0;
    }

    html, body {
      max-width: 100%;
      overflow-x: hidden;
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, Helvetica, Arial, sans-serif;
      line-height: 1.45;
      -webkit-font-smoothing: antialiased;
    }

    button, input, select, textarea {
      font-family: inherit;
      color: inherit;
    }

    /* Гарантуємо мінімум 16px для всіх полів вводу (без автозуму на iPhone) */
    input, select, textarea {
      font-size: 16px;
    }

    /* HEADER */
    .topbar {
      position: sticky;
      top: 0;
      z-index: 40;
      background: var(--surface);
      border-bottom: 1px solid var(--border);
      padding: 12px 20px;
    }

    .topbar-inner {
      max-width: 1440px;
      margin: 0 auto;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
    }

    .brand {
      display: flex;
      align-items: center;
      gap: 10px;
      font-weight: 700;
      font-size: 18px;
      letter-spacing: -0.02em;
    }

    .brand-logo {
      width: 34px;
      height: 34px;
      border-radius: 10px;
      background: linear-gradient(135deg, var(--primary), #6366f1);
      color: #ffffff;
      display: grid;
      place-items: center;
      font-size: 16px;
      font-weight: 800;
      flex-shrink: 0;
    }

    .brand-badge {
      font-size: 11px;
      font-weight: 600;
      padding: 2px 8px;
      border-radius: 999px;
      background: var(--primary-soft);
      color: var(--primary);
    }

    .topbar-actions {
      display: flex;
      align-items: center;
      gap: 10px;
      flex: 1;
      justify-content: flex-end;
      min-width: 240px;
    }

    .search-wrap {
      position: relative;
      flex: 1;
      max-width: 320px;
    }

    .search-input {
      width: 100%;
      padding: 9px 12px 9px 36px;
      border: 1px solid var(--border);
      border-radius: var(--radius-sm);
      background: var(--surface-alt);
      outline: none;
      transition: border-color var(--transition), box-shadow var(--transition);
    }

    .search-input:focus {
      border-color: var(--primary);
      box-shadow: 0 0 0 3px var(--primary-soft);
      background: var(--surface);
    }

    .search-icon {
      position: absolute;
      left: 11px;
      top: 50%;
      transform: translateY(-50%);
      color: var(--text-muted);
      pointer-events: none;
      font-size: 15px;
    }

    .btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      padding: 9px 15px;
      border-radius: var(--radius-sm);
      border: 1px solid transparent;
      font-size: 14px;
      font-weight: 600;
      cursor: pointer;
      transition: background var(--transition), border-color var(--transition), transform 0.1s ease;
      white-space: nowrap;
    }

    .btn:active {
      transform: scale(0.98);
    }

    .btn-primary {
      background: var(--primary);
      color: #ffffff;
    }

    .btn-primary:hover {
      background: var(--primary-hover);
    }

    .btn-secondary {
      background: var(--surface-alt);
      border-color: var(--border);
      color: var(--text);
    }

    .btn-secondary:hover {
      border-color: var(--border-strong);
      background: var(--border);
    }

    .btn-danger {
      background: var(--danger-soft);
      color: var(--danger);
      border-color: transparent;
    }

    .btn-danger:hover {
      background: var(--danger);
      color: #ffffff;
    }

    .btn-icon {
      width: 40px;
      height: 40px;
      padding: 0;
      font-size: 17px;
      flex-shrink: 0;
    }

    /* MAIN CONTAINER */
    .container {
      max-width: 1440px;
      margin: 0 auto;
      padding: 20px;
    }

    /* STATS BAR */
    .stats-grid {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 14px;
      margin-bottom: 20px;
    }

    .stat-card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 16px 18px;
      box-shadow: var(--shadow-sm);
    }

    .stat-label {
      font-size: 12px;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--text-muted);
      margin-bottom: 6px;
    }

    .stat-value {
      font-size: 24px;
      font-weight: 700;
      letter-spacing: -0.02em;
    }

    .stat-sub {
      font-size: 12px;
      color: var(--text-muted);
      margin-top: 4px;
    }

    .stat-value.success { color: var(--success); }
    .stat-value.primary { color: var(--primary); }

    /* MOBILE TABS (приховані на десктопі) */
    .mobile-tabs {
      display: none;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 8px;
      margin-bottom: 14px;
    }

    .mobile-tab {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      padding: 10px 12px;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius-sm);
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
      text-align: left;
      transition: all var(--transition);
    }

    .mobile-tab.active {
      border-color: var(--primary);
      background: var(--primary-soft);
      color: var(--primary);
    }

    .tab-badge {
      font-size: 12px;
      padding: 1px 7px;
      border-radius: 999px;
      background: var(--surface-alt);
      color: var(--text-muted);
      flex-shrink: 0;
    }

    .mobile-tab.active .tab-badge {
      background: var(--primary);
      color: #ffffff;
    }

    /* KANBAN BOARD */
    .kanban-board {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 16px;
      align-items: start;
    }

    .kanban-col {
      background: var(--surface-alt);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 12px;
      min-height: 460px;
      transition: border-color var(--transition), background var(--transition);
    }

    .kanban-col.drag-over {
      border-color: var(--primary);
      border-style: dashed;
      background: var(--primary-soft);
    }

    .col-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      padding: 4px 4px 12px 4px;
      border-bottom: 1px solid var(--border);
      margin-bottom: 12px;
    }

    .col-title-wrap {
      display: flex;
      align-items: center;
      gap: 8px;
      min-width: 0;
    }

    .col-dot {
      width: 10px;
      height: 10px;
      border-radius: 50%;
      flex-shrink: 0;
    }

    .dot-0 { background: var(--info); }
    .dot-1 { background: var(--warning); }
    .dot-2 { background: var(--purple); }
    .dot-3 { background: var(--success); }

    .col-title {
      font-size: 14px;
      font-weight: 700;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .col-meta {
      display: flex;
      align-items: center;
      gap: 6px;
      flex-shrink: 0;
    }

    .col-sum {
      font-size: 12px;
      font-weight: 600;
      color: var(--text-muted);
    }

    .col-count {
      font-size: 12px;
      font-weight: 700;
      padding: 2px 8px;
      border-radius: 999px;
      background: var(--surface);
      border: 1px solid var(--border);
      color: var(--text);
    }

    .col-cards {
      display: flex;
      flex-direction: column;
      gap: 10px;
      min-height: 80px;
    }

    .empty-col {
      text-align: center;
      padding: 28px 12px;
      color: var(--text-muted);
      font-size: 13px;
      border: 1px dashed var(--border);
      border-radius: var(--radius-sm);
    }

    /* LEAD CARD */
    .lead-card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius-sm);
      padding: 13px;
      box-shadow: var(--shadow-sm);
      cursor: pointer;
      transition: transform var(--transition), box-shadow var(--transition), border-color var(--transition);
    }

    .lead-card:hover {
      border-color: var(--border-strong);
      box-shadow: var(--shadow-md);
      transform: translateY(-1px);
    }

    .lead-card.dragging {
      opacity: 0.45;
      transform: scale(0.98);
    }

    .card-top {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 8px;
      margin-bottom: 6px;
    }

    .card-name {
      font-size: 15px;
      font-weight: 700;
      line-height: 1.3;
      word-break: break-word;
    }

    .card-budget {
      font-size: 14px;
      font-weight: 700;
      color: var(--primary);
      white-space: nowrap;
      flex-shrink: 0;
    }

    .card-phone {
      display: inline-block;
      font-size: 13px;
      color: var(--text-muted);
      text-decoration: none;
      margin-bottom: 10px;
    }

    .card-phone:hover {
      color: var(--primary);
      text-decoration: underline;
    }

    .card-tags {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      flex-wrap: wrap;
      margin-bottom: 10px;
    }

    .source-pill {
      font-size: 11px;
      font-weight: 600;
      padding: 2px 8px;
      border-radius: 6px;
      background: var(--surface-alt);
      border: 1px solid var(--border);
      color: var(--text-muted);
    }

    .card-meta-right {
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 11px;
      color: var(--text-muted);
    }

    .card-footer {
      border-top: 1px solid var(--border);
      padding-top: 9px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }

    .card-status-select {
      width: 100%;
      padding: 6px 8px;
      border-radius: 6px;
      border: 1px solid var(--border);
      background: var(--surface-alt);
      font-size: 16px;
      cursor: pointer;
      outline: none;
    }

    .card-status-select:focus {
      border-color: var(--primary);
    }

    /* MODALS */
    .modal-backdrop {
      position: fixed;
      inset: 0;
      background: rgba(15, 23, 42, 0.55);
      backdrop-filter: blur(3px);
      display: none;
      align-items: center;
      justify-content: center;
      padding: 16px;
      z-index: 100;
      overflow-y: auto;
    }

    .modal-backdrop.open {
      display: flex;
    }

    .modal {
      width: 100%;
      max-width: 560px;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 16px;
      box-shadow: var(--shadow-lg);
      overflow: hidden;
      max-height: calc(100vh - 32px);
      display: flex;
      flex-direction: column;
      animation: modalIn 0.16s ease-out;
    }

    @keyframes modalIn {
      from { opacity: 0; transform: translateY(10px) scale(0.98); }
      to { opacity: 1; transform: translateY(0) scale(1); }
    }

    .modal-header {
      padding: 16px 20px;
      border-bottom: 1px solid var(--border);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
    }

    .modal-title {
      font-size: 17px;
      font-weight: 700;
    }

    .modal-close {
      width: 34px;
      height: 34px;
      border-radius: 8px;
      border: 1px solid var(--border);
      background: var(--surface-alt);
      cursor: pointer;
      font-size: 18px;
      display: grid;
      place-items: center;
    }

    .modal-close:hover {
      background: var(--border);
    }

    .modal-body {
      padding: 20px;
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      gap: 16px;
    }

    .form-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 12px;
    }

    .form-group {
      display: flex;
      flex-direction: column;
      gap: 6px;
    }

    .form-group.full {
      grid-column: 1 / -1;
    }

    .form-label {
      font-size: 13px;
      font-weight: 600;
      color: var(--text-muted);
    }

    .form-control {
      width: 100%;
      padding: 10px 12px;
      border-radius: var(--radius-sm);
      border: 1px solid var(--border);
      background: var(--surface-alt);
      outline: none;
      transition: border-color var(--transition), box-shadow var(--transition);
    }

    .form-control:focus {
      border-color: var(--primary);
      background: var(--surface);
      box-shadow: 0 0 0 3px var(--primary-soft);
    }

    textarea.form-control {
      resize: vertical;
      min-height: 76px;
    }

    /* STATUS PILLS IN MODAL */
    .status-switcher {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 8px;
    }

    .status-pill-btn {
      padding: 9px 10px;
      border-radius: var(--radius-sm);
      border: 1px solid var(--border);
      background: var(--surface-alt);
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
      text-align: center;
      transition: all var(--transition);
    }

    .status-pill-btn.active {
      border-color: var(--primary);
      background: var(--primary);
      color: #ffffff;
    }

    .modal-actions {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-wrap: wrap;
      padding-top: 4px;
    }

    .modal-actions-right {
      display: flex;
      align-items: center;
      gap: 8px;
      margin-left: auto;
    }

    /* NOTES SECTION */
    .notes-section {
      border-top: 1px solid var(--border);
      padding-top: 16px;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }

    .notes-title {
      font-size: 14px;
      font-weight: 700;
      display: flex;
      align-items: center;
      justify-content: space-between;
    }

    .notes-list {
      display: flex;
      flex-direction: column;
      gap: 8px;
      max-height: 220px;
      overflow-y: auto;
    }

    .note-item {
      background: var(--surface-alt);
      border: 1px solid var(--border);
      border-radius: var(--radius-sm);
      padding: 10px 12px;
      font-size: 14px;
    }

    .note-text {
      white-space: pre-wrap;
      word-break: break-word;
      margin-bottom: 4px;
    }

    .note-date {
      font-size: 11px;
      color: var(--text-muted);
    }

    .note-form {
      display: flex;
      flex-direction: column;
      gap: 8px;
    }

    /* TOASTS */
    .toast-container {
      position: fixed;
      right: 18px;
      bottom: 18px;
      z-index: 200;
      display: flex;
      flex-direction: column;
      gap: 10px;
      max-width: min(390px, calc(100vw - 24px));
      pointer-events: none;
    }

    .toast {
      pointer-events: auto;
      background: var(--surface);
      border: 1px solid var(--border);
      border-left: 4px solid var(--primary);
      border-radius: var(--radius);
      padding: 13px 15px;
      box-shadow: var(--shadow-lg);
      animation: toastIn 0.2s ease-out;
    }

    .toast.success { border-left-color: var(--success); }
    .toast.error { border-left-color: var(--danger); }
    .toast.tg-demo { border-left-color: var(--tg-blue); }

    @keyframes toastIn {
      from { opacity: 0; transform: translateY(12px); }
      to { opacity: 1; transform: translateY(0); }
    }

    .toast-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      margin-bottom: 4px;
    }

    .toast-title {
      font-size: 13px;
      font-weight: 700;
      display: flex;
      align-items: center;
      gap: 6px;
    }

    .toast.tg-demo .toast-title {
      color: var(--tg-blue);
    }

    .toast-close {
      background: transparent;
      border: none;
      color: var(--text-muted);
      cursor: pointer;
      font-size: 16px;
      line-height: 1;
      padding: 2px;
    }

    .toast-body {
      font-size: 13px;
      color: var(--text);
      white-space: pre-line;
      word-break: break-word;
    }

    /* ADAPTATION FOR IPHONE & NARROW SCREENS (<= 768px) */
    @media (max-width: 1080px) {
      .stats-grid {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
      .kanban-board {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
    }

    @media (max-width: 768px) {
      .topbar {
        padding: 10px 14px;
      }

      .topbar-inner {
        flex-direction: column;
        align-items: stretch;
        gap: 10px;
      }

      .brand {
        justify-content: space-between;
      }

      .topbar-actions {
        width: 100%;
        min-width: 0;
      }

      .search-wrap {
        max-width: none;
      }

      .container {
        padding: 14px;
      }

      .stats-grid {
        grid-template-columns: repeat(2, minmax(0, 1fr));
        gap: 10px;
        margin-bottom: 14px;
      }

      .stat-card {
        padding: 12px 14px;
      }

      .stat-value {
        font-size: 19px;
      }

      .mobile-tabs {
        display: grid;
      }

      .kanban-board {
        display: block;
      }

      .kanban-col {
        display: none;
        min-height: 300px;
      }

      .kanban-col.mobile-active {
        display: block;
      }

      .form-grid {
        grid-template-columns: 1fr;
      }

      .modal-backdrop {
        padding: 10px;
        align-items: flex-end;
      }

      .modal {
        max-height: calc(100vh - 20px);
        border-radius: 16px;
      }

      .toast-container {
        left: 12px;
        right: 12px;
        bottom: 12px;
        max-width: none;
      }
    }
  </style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-inner">
      <div class="brand">
        <div style="display:flex;align-items:center;gap:10px;">
          <div class="brand-logo">C</div>
          <span>Міні-CRM</span>
        </div>
        <span class="brand-badge">Воронка продажів</span>
      </div>

      <div class="topbar-actions">
        <div class="search-wrap">
          <span class="search-icon">🔍</span>
          <input
            type="search"
            id="searchInput"
            class="search-input"
            placeholder="Пошук за ім'ям, телефоном..."
            autocomplete="off"
          />
        </div>
        <button id="themeToggle" class="btn btn-secondary btn-icon" title="Змінити тему" aria-label="Змінити тему">🌙</button>
        <button id="openCreateBtn" class="btn btn-primary">+ Нова заявка</button>
      </div>
    </div>
  </header>

  <main class="container">
    <section class="stats-grid" aria-label="Статистика">
      <div class="stat-card">
        <div class="stat-label">Всього заявок</div>
        <div class="stat-value" id="statTotal">0</div>
        <div class="stat-sub" id="statTotalSub">У всіх етапах</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">Сума в роботі</div>
        <div class="stat-value primary" id="statInProgress">0 ₴</div>
        <div class="stat-sub">Активна воронка</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">Закриті угоди</div>
        <div class="stat-value success" id="statClosed">0 ₴</div>
        <div class="stat-sub" id="statClosedSub">Статус «Успішно»</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">Конверсія</div>
        <div class="stat-value" id="statConversion">0%</div>
        <div class="stat-sub">Доля успішних угод</div>
      </div>
    </section>

    <nav class="mobile-tabs" id="mobileTabs" aria-label="Етапи воронки"></nav>
    <section class="kanban-board" id="kanbanBoard" aria-label="Канбан-дошка"></section>
  </main>

  <!-- МОДАЛКА СТВОРЕННЯ ЗАЯВКИ -->
  <div class="modal-backdrop" id="createModal" role="dialog" aria-modal="true" aria-labelledby="createModalTitle">
    <div class="modal">
      <div class="modal-header">
        <h2 class="modal-title" id="createModalTitle">Нова заявка</h2>
        <button type="button" class="modal-close" data-close="createModal" aria-label="Закрити">✕</button>
      </div>
      <form id="createForm" class="modal-body">
        <div class="form-grid">
          <div class="form-group full">
            <label class="form-label" for="createName">Ім'я клієнта *</label>
            <input type="text" id="createName" class="form-control" placeholder="Наприклад, Іван Петренко" required />
          </div>
          <div class="form-group">
            <label class="form-label" for="createPhone">Телефон *</label>
            <input type="tel" id="createPhone" class="form-control" placeholder="+380 67 000 00 00" required />
          </div>
          <div class="form-group">
            <label class="form-label" for="createBudget">Бюджет (грн)</label>
            <input type="number" id="createBudget" class="form-control" min="0" step="100" placeholder="15000" value="0" />
          </div>
          <div class="form-group">
            <label class="form-label" for="createSource">Джерело</label>
            <select id="createSource" class="form-control">
              <option value="Instagram">Instagram</option>
              <option value="Сайт">Сайт</option>
              <option value="Telegram">Telegram</option>
              <option value="Google Ads">Google Ads</option>
              <option value="Рекомендація">Рекомендація</option>
              <option value="OLX">OLX</option>
              <option value="Інше">Інше</option>
            </select>
          </div>
          <div class="form-group">
            <label class="form-label" for="createStatus">Початковий етап</label>
            <select id="createStatus" class="form-control">
              <option value="Нова заявка">Нова заявка</option>
              <option value="В роботі">В роботі</option>
              <option value="Виставлено рахунок">Виставлено рахунок</option>
              <option value="Успішно">Успішно</option>
            </select>
          </div>
        </div>
        <div class="modal-actions">
          <div class="modal-actions-right">
            <button type="button" class="btn btn-secondary" data-close="createModal">Скасувати</button>
            <button type="submit" class="btn btn-primary">Створити заявку</button>
          </div>
        </div>
      </form>
    </div>
  </div>

  <!-- МОДАЛКА КАРТКИ КЛІЄНТА -->
  <div class="modal-backdrop" id="detailModal" role="dialog" aria-modal="true" aria-labelledby="detailModalTitle">
    <div class="modal">
      <div class="modal-header">
        <div>
          <h2 class="modal-title" id="detailModalTitle">Картка клієнта</h2>
          <div style="font-size:12px;color:var(--text-muted);" id="detailCreatedAt"></div>
        </div>
        <button type="button" class="modal-close" data-close="detailModal" aria-label="Закрити">✕</button>
      </div>
      <div class="modal-body">
        <form id="editForm" style="display:flex;flex-direction:column;gap:14px;">
          <input type="hidden" id="editId" />
          <div class="form-group">
            <label class="form-label">Етап воронки</label>
            <div class="status-switcher" id="modalStatusSwitcher"></div>
          </div>

          <div class="form-grid">
            <div class="form-group full">
              <label class="form-label" for="editName">Ім'я клієнта *</label>
              <input type="text" id="editName" class="form-control" required />
            </div>
            <div class="form-group">
              <label class="form-label" for="editPhone">Телефон *</label>
              <input type="tel" id="editPhone" class="form-control" required />
            </div>
            <div class="form-group">
              <label class="form-label" for="editBudget">Бюджет (грн)</label>
              <input type="number" id="editBudget" class="form-control" min="0" step="100" />
            </div>
            <div class="form-group full">
              <label class="form-label" for="editSource">Джерело</label>
              <select id="editSource" class="form-control">
                <option value="Instagram">Instagram</option>
                <option value="Сайт">Сайт</option>
                <option value="Telegram">Telegram</option>
                <option value="Google Ads">Google Ads</option>
                <option value="Рекомендація">Рекомендація</option>
                <option value="OLX">OLX</option>
                <option value="Інше">Інше</option>
              </select>
            </div>
          </div>

          <div class="modal-actions">
            <button type="button" id="deleteLeadBtn" class="btn btn-danger">Видалити</button>
            <div class="modal-actions-right">
              <button type="button" class="btn btn-secondary" data-close="detailModal">Закрити</button>
              <button type="submit" class="btn btn-primary">Зберегти зміни</button>
            </div>
          </div>
        </form>

        <div class="notes-section">
          <div class="notes-title">
            <span>Коментарі та історія</span>
            <span id="notesCountBadge" style="font-size:12px;color:var(--text-muted);">0</span>
          </div>
          <div class="notes-list" id="notesList"></div>
          <form id="noteForm" class="note-form">
            <textarea
              id="noteText"
              class="form-control"
              placeholder="Додати нотатку щодо клієнта..."
              required
            ></textarea>
            <div style="display:flex;justify-content:flex-end;">
              <button type="submit" class="btn btn-secondary">+ Додати нотатку</button>
            </div>
          </form>
        </div>
      </div>
    </div>
  </div>

  <div class="toast-container" id="toastContainer"></div>

  <script>
    const STATUSES = [
      "Нова заявка",
      "В роботі",
      "Виставлено рахунок",
      "Успішно"
    ];

    const state = {
      leads: [],
      search: "",
      activeMobileStatus: STATUSES[0],
      currentLeadId: null,
      currentLeadStatus: STATUSES[0],
      deleteConfirmPending: false,
      draggedLeadId: null
    };

    // --- УТИЛІТИ ---
    function escapeHtml(str) {
      return String(str ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
    }

    function formatMoney(num) {
      const value = Number(num) || 0;
      return new Intl.NumberFormat("uk-UA", {
        maximumFractionDigits: 0
      }).format(value) + " ₴";
    }

    function showToast(title, message, type = "info", duration = 4200) {
      const container = document.getElementById("toastContainer");
      const toast = document.createElement("div");
      toast.className = "toast " + type;

      const icon = type === "tg-demo" ? "✈️" : type === "success" ? "✅" : type === "error" ? "⚠️" : "ℹ️";
      toast.innerHTML = `
        <div class="toast-head">
          <div class="toast-title"><span>${icon}</span><span>${escapeHtml(title)}</span></div>
          <button type="button" class="toast-close" aria-label="Закрити">✕</button>
        </div>
        <div class="toast-body">${escapeHtml(message)}</div>
      `;

      const closeBtn = toast.querySelector(".toast-close");
      const removeToast = () => {
        if (toast.parentNode) toast.parentNode.removeChild(toast);
      };
      closeBtn.addEventListener("click", removeToast);

      container.appendChild(toast);
      if (duration > 0) {
        setTimeout(removeToast, duration);
      }
    }

    function handleTelegramFeedback(payload) {
      if (payload && payload.demo_tg && payload.tg_message) {
        showToast(
          "Telegram (Демо-режим)",
          payload.tg_message,
          "tg-demo",
          8500
        );
      }
    }

    async function apiRequest(url, options = {}) {
      const res = await fetch(url, {
        headers: { "Content-Type": "application/json", ...(options.headers || {}) },
        ...options
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.error || "Сталася помилка запиту.");
      }
      return data;
    }

    // --- ТЕМА ---
    function initTheme() {
      const saved = localStorage.getItem("crm_theme") || "light";
      applyTheme(saved);
      document.getElementById("themeToggle").addEventListener("click", () => {
        const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
        applyTheme(next);
        localStorage.setItem("crm_theme", next);
      });
    }

    function applyTheme(theme) {
      document.documentElement.setAttribute("data-theme", theme);
      document.getElementById("themeToggle").textContent = theme === "dark" ? "☀️" : "🌙";
    }

    // --- ЗАВАНТАЖЕННЯ ТА РЕНДЕР ---
    async function loadLeads() {
      try {
        const data = await apiRequest("/api/leads");
        state.leads = data.leads || [];
        renderAll();
      } catch (err) {
        showToast("Помилка", err.message, "error");
      }
    }

    function getFilteredLeads() {
      const q = state.search.trim().toLowerCase();
      if (!q) return state.leads;
      return state.leads.filter((lead) =>
        lead.name.toLowerCase().includes(q) ||
        lead.phone.toLowerCase().includes(q) ||
        lead.source.toLowerCase().includes(q)
      );
    }

    function renderStats() {
      const leads = state.leads;
      const total = leads.length;
      const closedLeads = leads.filter((l) => l.status === "Успішно");
      const activeLeads = leads.filter((l) => l.status !== "Успішно");

      const inProgressSum = activeLeads.reduce((acc, l) => acc + (Number(l.budget) || 0), 0);
      const closedSum = closedLeads.reduce((acc, l) => acc + (Number(l.budget) || 0), 0);
      const conversion = total > 0 ? ((closedLeads.length / total) * 100).toFixed(1) : "0.0";

      document.getElementById("statTotal").textContent = total;
      document.getElementById("statTotalSub").textContent = `Активних: ${activeLeads.length}`;
      document.getElementById("statInProgress").textContent = formatMoney(inProgressSum);
      document.getElementById("statClosed").textContent = formatMoney(closedSum);
      document.getElementById("statClosedSub").textContent = `Угод: ${closedLeads.length}`;
      document.getElementById("statConversion").textContent = conversion + "%";
    }

    function renderMobileTabs(filtered) {
      const nav = document.getElementById("mobileTabs");
      nav.innerHTML = STATUSES.map((status) => {
        const count = filtered.filter((l) => l.status === status).length;
        const activeClass = state.activeMobileStatus === status ? "active" : "";
        return `
          <button type="button" class="mobile-tab ${activeClass}" data-status="${escapeHtml(status)}">
            <span>${escapeHtml(status)}</span>
            <span class="tab-badge">${count}</span>
          </button>
        `;
      }).join("");

      nav.querySelectorAll(".mobile-tab").forEach((btn) => {
        btn.addEventListener("click", () => {
          state.activeMobileStatus = btn.dataset.status;
          renderAll();
        });
      });
    }

    function renderKanban(filtered) {
      const board = document.getElementById("kanbanBoard");
      board.innerHTML = STATUSES.map((status, idx) => {
        const colLeads = filtered.filter((l) => l.status === status);
        const colSum = colLeads.reduce((acc, l) => acc + (Number(l.budget) || 0), 0);
        const mobileClass = state.activeMobileStatus === status ? "mobile-active" : "";

        const cardsHtml = colLeads.length === 0
          ? `<div class="empty-col">Немає заявок на цьому етапі</div>`
          : colLeads.map((lead) => renderCardHtml(lead)).join("");

        return `
          <div class="kanban-col ${mobileClass}" data-status="${escapeHtml(status)}">
            <div class="col-header">
              <div class="col-title-wrap">
                <span class="col-dot dot-${idx}"></span>
                <span class="col-title">${escapeHtml(status)}</span>
              </div>
              <div class="col-meta">
                <span class="col-sum">${formatMoney(colSum)}</span>
                <span class="col-count">${colLeads.length}</span>
              </div>
            </div>
            <div class="col-cards">${cardsHtml}</div>
          </div>
        `;
      }).join("");

      bindKanbanEvents();
    }

    function renderCardHtml(lead) {
      const optionsHtml = STATUSES.map((s) =>
        `<option value="${escapeHtml(s)}" ${lead.status === s ? "selected" : ""}>${escapeHtml(s)}</option>`
      ).join("");

      const cleanPhone = escapeHtml(lead.phone);
      const telHref = "tel:" + encodeURIComponent(lead.phone.replace(/[^\d+]/g, ""));
      const notesCount = Number(lead.notes_count) || 0;

      return `
        <article class="lead-card" draggable="true" data-id="${lead.id}">
          <div class="card-top">
            <div class="card-name">${escapeHtml(lead.name)}</div>
            <div class="card-budget">${formatMoney(lead.budget)}</div>
          </div>
          <a class="card-phone" href="${telHref}">${cleanPhone}</a>
          <div class="card-tags">
            <span class="source-pill">${escapeHtml(lead.source)}</span>
            <div class="card-meta-right">
              <span>💬 ${notesCount}</span>
              <span>${escapeHtml((lead.created_at || "").slice(5, 16))}</span>
            </div>
          </div>
          <div class="card-footer">
            <select class="card-status-select" data-lead-id="${lead.id}" aria-label="Змінити статус">
              ${optionsHtml}
            </select>
          </div>
        </article>
      `;
    }

    function bindKanbanEvents() {
      document.querySelectorAll(".lead-card").forEach((card) => {
        const id = Number(card.dataset.id);

        card.addEventListener("click", (e) => {
          if (e.target.closest("select") || e.target.closest("a")) return;
          openDetailModal(id);
        });

        card.addEventListener("dragstart", (e) => {
          state.draggedLeadId = id;
          card.classList.add("dragging");
          if (e.dataTransfer) {
            e.dataTransfer.effectAllowed = "move";
            e.dataTransfer.setData("text/plain", String(id));
          }
        });

        card.addEventListener("dragend", () => {
          state.draggedLeadId = null;
          card.classList.remove("dragging");
          document.querySelectorAll(".kanban-col.drag-over").forEach((c) => c.classList.remove("drag-over"));
        });
      });

      document.querySelectorAll(".card-status-select").forEach((select) => {
        select.addEventListener("click", (e) => e.stopPropagation());
        select.addEventListener("change", async (e) => {
          e.stopPropagation();
          const id = Number(select.dataset.leadId);
          await updateLeadStatus(id, select.value);
        });
      });

      document.querySelectorAll(".kanban-col").forEach((col) => {
        col.addEventListener("dragover", (e) => {
          e.preventDefault();
          col.classList.add("drag-over");
        });

        col.addEventListener("dragleave", (e) => {
          if (!col.contains(e.relatedTarget)) {
            col.classList.remove("drag-over");
          }
        });

        col.addEventListener("drop", async (e) => {
          e.preventDefault();
          col.classList.remove("drag-over");
          const leadId = state.draggedLeadId || Number(e.dataTransfer?.getData("text/plain"));
          const newStatus = col.dataset.status;
          if (leadId && newStatus) {
            await updateLeadStatus(leadId, newStatus);
          }
        });
      });
    }

    function renderAll() {
      const filtered = getFilteredLeads();
      renderStats();
      renderMobileTabs(filtered);
      renderKanban(filtered);
    }

    // --- ОПЕРАЦІЇ З ЗАЯВКАМИ ---
    async function updateLeadStatus(leadId, newStatus) {
      const existing = state.leads.find((l) => l.id === leadId);
      if (!existing || existing.status === newStatus) return;

      try {
        const res = await apiRequest(`/api/leads/${leadId}`, {
          method: "PUT",
          body: JSON.stringify({ status: newStatus })
        });
        const idx = state.leads.findIndex((l) => l.id === leadId);
        if (idx !== -1) {
          state.leads[idx] = { ...state.leads[idx], ...res.lead };
        }
        renderAll();
        showToast("Статус оновлено", `${existing.name} → «${newStatus}»`, "success", 2800);
        handleTelegramFeedback(res);
      } catch (err) {
        showToast("Помилка", err.message, "error");
        renderAll();
      }
    }

    // --- МОДАЛКИ ---
    function openModal(id) {
      document.getElementById(id).classList.add("open");
    }

    function closeModal(id) {
      document.getElementById(id).classList.remove("open");
      if (id === "detailModal") {
        state.currentLeadId = null;
        resetDeleteButton();
      }
    }

    function resetDeleteButton() {
      state.deleteConfirmPending = false;
      const btn = document.getElementById("deleteLeadBtn");
      btn.textContent = "Видалити";
    }

    function ensureSourceOption(selectEl, value) {
      const exists = Array.from(selectEl.options).some((opt) => opt.value === value);
      if (!exists && value) {
        const opt = document.createElement("option");
        opt.value = value;
        opt.textContent = value;
        selectEl.appendChild(opt);
      }
      selectEl.value = value || "Інше";
    }

    function renderModalStatusSwitcher() {
      const container = document.getElementById("modalStatusSwitcher");
      container.innerHTML = STATUSES.map((status) => `
        <button
          type="button"
          class="status-pill-btn ${state.currentLeadStatus === status ? "active" : ""}"
          data-status="${escapeHtml(status)}"
        >${escapeHtml(status)}</button>
      `).join("");

      container.querySelectorAll(".status-pill-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          state.currentLeadStatus = btn.dataset.status;
          renderModalStatusSwitcher();
        });
      });
    }

    function renderNotes(notes) {
      const list = document.getElementById("notesList");
      document.getElementById("notesCountBadge").textContent = String(notes.length);

      if (!notes.length) {
        list.innerHTML = `<div class="empty-col" style="padding:16px;">Поки немає нотаток по цьому клієнту</div>`;
        return;
      }

      list.innerHTML = notes.map((note) => `
        <div class="note-item">
          <div class="note-text">${escapeHtml(note.text)}</div>
          <div class="note-date">${escapeHtml(note.created_at)}</div>
        </div>
      `).join("");
    }

    async function openDetailModal(leadId) {
      try {
        const data = await apiRequest(`/api/leads/${leadId}`);
        const lead = data.lead;
        state.currentLeadId = lead.id;
        state.currentLeadStatus = lead.status;
        resetDeleteButton();

        document.getElementById("detailModalTitle").textContent = lead.name;
        document.getElementById("detailCreatedAt").textContent = `Створено: ${lead.created_at}`;
        document.getElementById("editId").value = lead.id;
        document.getElementById("editName").value = lead.name;
        document.getElementById("editPhone").value = lead.phone;
        document.getElementById("editBudget").value = lead.budget;
        ensureSourceOption(document.getElementById("editSource"), lead.source);
        document.getElementById("noteText").value = "";

        renderModalStatusSwitcher();
        renderNotes(data.notes || []);
        openModal("detailModal");
      } catch (err) {
        showToast("Помилка", err.message, "error");
      }
    }

    // --- ПОДІЇ ФОРМ ---
    function bindEvents() {
      document.getElementById("searchInput").addEventListener("input", (e) => {
        state.search = e.target.value;
        renderAll();
      });

      document.getElementById("openCreateBtn").addEventListener("click", () => {
        document.getElementById("createForm").reset();
        document.getElementById("createBudget").value = "0";
        document.getElementById("createStatus").value = state.activeMobileStatus || STATUSES[0];
        openModal("createModal");
        setTimeout(() => document.getElementById("createName").focus(), 60);
      });

      document.querySelectorAll("[data-close]").forEach((btn) => {
        btn.addEventListener("click", () => closeModal(btn.dataset.close));
      });

      document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
        backdrop.addEventListener("click", (e) => {
          if (e.target === backdrop) closeModal(backdrop.id);
        });
      });

      document.addEventListener("keydown", (e) => {
        if (e.key === "Escape") {
          closeModal("createModal");
          closeModal("detailModal");
        }
      });

      // Створення заявки
      document.getElementById("createForm").addEventListener("submit", async (e) => {
        e.preventDefault();
        const payload = {
          name: document.getElementById("createName").value.trim(),
          phone: document.getElementById("createPhone").value.trim(),
          budget: Number(document.getElementById("createBudget").value) || 0,
          source: document.getElementById("createSource").value,
          status: document.getElementById("createStatus").value
        };

        try {
          const res = await apiRequest("/api/leads", {
            method: "POST",
            body: JSON.stringify(payload)
          });
          state.leads.unshift(res.lead);
          state.activeMobileStatus = res.lead.status;
          renderAll();
          closeModal("createModal");
          showToast("Заявку створено", `Клієнт ${res.lead.name} доданий у воронку.`, "success", 3200);
          handleTelegramFeedback(res);
        } catch (err) {
          showToast("Помилка", err.message, "error");
        }
      });

      // Редагування заявки
      document.getElementById("editForm").addEventListener("submit", async (e) => {
        e.preventDefault();
        const id = Number(document.getElementById("editId").value);
        const payload = {
          name: document.getElementById("editName").value.trim(),
          phone: document.getElementById("editPhone").value.trim(),
          budget: Number(document.getElementById("editBudget").value) || 0,
          source: document.getElementById("editSource").value,
          status: state.currentLeadStatus
        };

        try {
          const res = await apiRequest(`/api/leads/${id}`, {
            method: "PUT",
            body: JSON.stringify(payload)
          });
          const idx = state.leads.findIndex((l) => l.id === id);
          if (idx !== -1) {
            state.leads[idx] = { ...state.leads[idx], ...res.lead };
          }
          renderAll();
          closeModal("detailModal");
          showToast("Збережено", `Дані клієнта ${res.lead.name} оновлено.`, "success", 2800);
          handleTelegramFeedback(res);
        } catch (err) {
          showToast("Помилка", err.message, "error");
        }
      });

      // Видалення заявки (у 2 кліки)
      document.getElementById("deleteLeadBtn").addEventListener("click", async () => {
        if (!state.currentLeadId) return;
        const btn = document.getElementById("deleteLeadBtn");

        if (!state.deleteConfirmPending) {
          state.deleteConfirmPending = true;
          btn.textContent = "Точно видалити?";
          return;
        }

        try {
          await apiRequest(`/api/leads/${state.currentLeadId}`, { method: "DELETE" });
          state.leads = state.leads.filter((l) => l.id !== state.currentLeadId);
          renderAll();
          closeModal("detailModal");
          showToast("Видалено", "Заявку видалено з бази.", "info", 2800);
        } catch (err) {
          showToast("Помилка", err.message, "error");
          resetDeleteButton();
        }
      });

      // Додавання нотатки
      document.getElementById("noteForm").addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!state.currentLeadId) return;
        const textarea = document.getElementById("noteText");
        const text = textarea.value.trim();
        if (!text) return;

        try {
          await apiRequest(`/api/leads/${state.currentLeadId}/notes`, {
            method: "POST",
            body: JSON.stringify({ text })
          });
          textarea.value = "";
          const refreshed = await apiRequest(`/api/leads/${state.currentLeadId}`);
          renderNotes(refreshed.notes || []);

          const lead = state.leads.find((l) => l.id === state.currentLeadId);
          if (lead) {
            lead.notes_count = (refreshed.notes || []).length;
            renderAll();
          }
          showToast("Нотатку додано", "Коментар збережено в історії клієнта.", "success", 2400);
        } catch (err) {
          showToast("Помилка", err.message, "error");
        }
      });
    }

    initTheme();
    bindEvents();
    loadLeads();
  </script>
</body>
</html>
"""


# ==============================================================================
# FLASK МАРШРУТИ
# ==============================================================================
@app.route("/", methods=["GET"])
def index():
    return Response(HTML_TEMPLATE, mimetype="text/html; charset=utf-8")


@app.route("/api/leads", methods=["GET"])
def get_leads():
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT
                l.id, l.name, l.phone, l.budget, l.source, l.status, l.created_at,
                COUNT(n.id) AS notes_count
            FROM leads l
            LEFT JOIN notes n ON n.lead_id = l.id
            GROUP BY l.id
            ORDER BY l.id DESC
            """
        ).fetchall()
    return jsonify({"leads": [serialize_lead(row) for row in rows]})


@app.route("/api/leads", methods=["POST"])
def create_lead():
    data = request.get_json(silent=True)
    cleaned, error = validate_lead_payload(data, partial=False)
    if error:
        return jsonify({"error": error}), 400

    created_at = now_str()
    with get_db() as conn:
        cursor = conn.execute(
            """
            INSERT INTO leads (name, phone, budget, source, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                cleaned["name"],
                cleaned["phone"],
                cleaned["budget"],
                cleaned["source"],
                cleaned["status"],
                created_at,
            ),
        )
        lead_id = cursor.lastrowid
        conn.commit()
        row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()

    lead = serialize_lead(row)
    tg_result = trigger_telegram_notification("created", lead)
    return (
        jsonify(
            {
                "lead": lead,
                "demo_tg": tg_result["demo_tg"],
                "tg_message": tg_result["tg_message"],
            }
        ),
        201,
    )


@app.route("/api/leads/<int:lead_id>", methods=["GET"])
def get_lead_detail(lead_id):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
        if not row:
            return jsonify({"error": "Заявку не знайдено."}), 404

        notes_rows = conn.execute(
            """
            SELECT id, lead_id, text, created_at
            FROM notes
            WHERE lead_id = ?
            ORDER BY id DESC
            """,
            (lead_id,),
        ).fetchall()

    lead = serialize_lead(row)
    lead["notes_count"] = len(notes_rows)
    return jsonify({"lead": lead, "notes": [dict(n) for n in notes_rows]})


@app.route("/api/leads/<int:lead_id>", methods=["PUT", "PATCH"])
def update_lead(lead_id):
    data = request.get_json(silent=True)
    cleaned, error = validate_lead_payload(data, partial=True)
    if error:
        return jsonify({"error": error}), 400
    if not cleaned:
        return jsonify({"error": "Немає полів для оновлення."}), 400

    with get_db() as conn:
        existing = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
        if not existing:
            return jsonify({"error": "Заявку не знайдено."}), 404

        old_status = existing["status"]
        updated_fields = {
            "name": cleaned.get("name", existing["name"]),
            "phone": cleaned.get("phone", existing["phone"]),
            "budget": cleaned.get("budget", existing["budget"]),
            "source": cleaned.get("source", existing["source"]),
            "status": cleaned.get("status", existing["status"]),
        }

        conn.execute(
            """
            UPDATE leads
            SET name = ?, phone = ?, budget = ?, source = ?, status = ?
            WHERE id = ?
            """,
            (
                updated_fields["name"],
                updated_fields["phone"],
                updated_fields["budget"],
                updated_fields["source"],
                updated_fields["status"],
                lead_id,
            ),
        )
        conn.commit()

        row = conn.execute(
            """
            SELECT
                l.id, l.name, l.phone, l.budget, l.source, l.status, l.created_at,
                COUNT(n.id) AS notes_count
            FROM leads l
            LEFT JOIN notes n ON n.lead_id = l.id
            WHERE l.id = ?
            GROUP BY l.id
            """,
            (lead_id,),
        ).fetchone()

    lead = serialize_lead(row)
    response_payload = {"lead": lead, "demo_tg": False, "tg_message": ""}

    if old_status != "Успішно" and lead["status"] == "Успішно":
        tg_result = trigger_telegram_notification("won", lead)
        response_payload["demo_tg"] = tg_result["demo_tg"]
        response_payload["tg_message"] = tg_result["tg_message"]

    return jsonify(response_payload)


@app.route("/api/leads/<int:lead_id>", methods=["DELETE"])
def delete_lead(lead_id):
    with get_db() as conn:
        existing = conn.execute("SELECT id FROM leads WHERE id = ?", (lead_id,)).fetchone()
        if not existing:
            return jsonify({"error": "Заявку не знайдено."}), 404
        conn.execute("DELETE FROM leads WHERE id = ?", (lead_id,))
        conn.commit()
    return jsonify({"deleted": True, "id": lead_id})


@app.route("/api/leads/<int:lead_id>/notes", methods=["POST"])
def add_note(lead_id):
    data = request.get_json(silent=True) or {}
    text = str(data.get("text", "")).strip()
    if not text:
        return jsonify({"error": "Текст нотатки не може бути порожнім."}), 400

    created_at = now_str()
    with get_db() as conn:
        existing = conn.execute("SELECT id FROM leads WHERE id = ?", (lead_id,)).fetchone()
        if not existing:
            return jsonify({"error": "Заявку не знайдено."}), 404

        cursor = conn.execute(
            "INSERT INTO notes (lead_id, text, created_at) VALUES (?, ?, ?)",
            (lead_id, text, created_at),
        )
        note_id = cursor.lastrowid
        conn.commit()
        row = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()

    return jsonify({"note": dict(row)}), 201


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=False, threaded=True)