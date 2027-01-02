#!/usr/bin/env python3
"""問達工作室「作品」頁建置程式。

用法：
    python3 tools/build_works.py   （先跑 tools/build.py，再跑這支）

產生 works/index.html。版面樣式沿用 blog/index.html 的 <head>（請先跑過 tools/build.py）。
作品資料在下面的 WORKS；圖片放在 works/img/。
所有說明只寫 repo README 裡查得到的事實。情境與資料都是模擬的，頁面開頭會註明。
"""
from __future__ import annotations

import html
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GH = "https://github.com/hn83320589/"
BLOG = "../blog/"

GROUPS = [
    ("店家與小型業務系統", "把 LINE、紙本和 Excel 換成查得到紀錄的系統。"),
    ("維運與監控", "系統出事時，讓該知道的人知道。"),
    ("平台", ""),
]

WORKS = [
    {
        "group": 0,
        "title": "水電材料批發訂單系統",
        "repo": "PESOrderSystem",
        "img": "pes.jpg",
        "alt": "代客下單畫面：左邊是品項與數量，右邊是熟客最近 10 筆叫貨紀錄",
        "lead": "把「LINE 接單、紙本、Excel 對帳」換成內部後台，加上給熟客用手機叫貨的網頁。核心要求是每一筆庫存與金額變動都查得到來源，而且不能超賣。",
        "points": [
            "庫存每筆異動都留流水帳，進貨與盤點調整要填原因",
            "熟客用 LINE 登入，照上次叫的貨一鍵再叫；連按送出也只成立一張單",
            "月結對帳依出貨月份彙總，匯出 Excel；訂貨單補印內容與原單相同",
        ],
        "tech": ["Laravel", "Vue 3", "MySQL", "LINE Login／Messaging API"],
        "related": [("庫存別直接改數字，改成每次異動記一筆流水帳", "inventory-ledger/"), ("先查再扣擋不住超賣，包了交易也一樣", "prevent-overselling/")],
    },
    {
        "group": 0,
        "title": "熱炒店候位叫號與帶位",
        "repo": "QueueTable",
        "img": "queuetable.jpg",
        "alt": "帶位平板畫面：左邊是候位名單，右邊是各桌狀態與建議帶位",
        "lead": "約 80 席的熱炒店，尖峰常有 30 組以上客人在門外等，紙本喊號常為跳號、插隊起爭執。把候位變成公平、可稽核的佇列。",
        "points": [
            "掃 QR Code 取號，手機即時顯示前面還有幾組、預估等多久",
            "帶位平板建議叫哪一組、帶到哪一桌，必要時併桌；同一組最多被跳過 3 次",
            "看板與顧客頁用 WebSocket 即時更新；附尖峰模擬器，量測預估誤差並驗證跳號上限",
        ],
        "tech": ["Laravel 13", "Laravel Reverb", "Vue 3 + TypeScript", "SQLite"],
        "tests": "232 個測試案例",
    },
    {
        "group": 0,
        "title": "才藝教室點數與補課管理",
        "repo": "Lesson-Credits",
        "img": "lesson-credits.jpg",
        "alt": "退費試算畫面：列出每批點數的單價、剩餘堂數與可退金額",
        "lead": "取代 Excel 與紙本點名卡，讓「請過假怎麼還扣點」「點數什麼時候過期」「中途不上要退多少」都能從系統紀錄直接回答。",
        "points": [
            "每次購買形成一批點數，單價在購買當下快照，方案日後調價不影響",
            "點名、請假、補課預約、停課日都照同一套規則扣點",
            "退費依各批點數的單價試算；店長與老師權限分開",
        ],
        "tech": [".NET 10", "Blazor", "EF Core", "SQLite"],
        "tests": "73 個測試",
    },
    {
        "group": 0,
        "title": "小店銀行對帳工具",
        "repo": "LedgerMatch",
        "img": "ledgermatch.jpg",
        "alt": "配對工作台：上方是自動配對的銀行交易與收款單，下方是待人工配對的項目",
        "lead": "給小型店家的桌面對帳工具：匯入兩家格式不同的銀行對帳單與自己開的收款單，自動配對並標出對不上的項目。",
        "points": [
            "支援 Big5、借貸雙欄、民國年等不同的銀行匯出格式",
            "支出可以歸類、拆分，月底產出能交給會計的銀行餘額調節表",
            "金額一律用整數「分」計算；已結帳月份改為唯讀",
        ],
        "tech": ["C#", ".NET 9", "WinUI 3", "SQLite"],
        "tests": "338 個自動化測試，含十萬筆資料的效能測試",
        "related": [("月結匯出比收據加總少了 154 元", "money-rounding-double/")],
    },
    {
        "group": 0,
        "title": "磁磚排版與報價",
        "repo": "TilePlan",
        "demo": "https://hn83320589.github.io/TilePlan/",
        "img": "tileplan.jpg",
        "alt": "排版結果畫面：浴室平面圖上的磁磚排列，右邊是材料數量",
        "lead": "給泥作工班用的地坪排版工具：畫出房間，或輸入現場量的牆長與對角線推算形狀，自動排磚、產生切割清單、估算材料，最後印出報價單。",
        "points": [
            "支援正排、交丁、45° 斜貼，可加入柱子、浴缸等不鋪設區",
            "每一片原磚要切成哪幾塊、分別鋪在哪裡，列成切割清單",
            "純前端，資料自動存在瀏覽器裡",
        ],
        "tech": [".NET 10", "Blazor WebAssembly"],
        "tests": "107 個單元、手算與性質測試",
    },
    {
        "group": 1,
        "title": "排程任務心跳監控",
        "repo": "Heartbeat_Watchdog",
        "img": "heartbeat.jpg",
        "alt": "服務執行紀錄：監控項目狀態變化與通知重試的 log",
        "lead": "夜間 ETL、備份這類排程跑完就 ping 一下；該來的 ping 沒來，或任務主動回報失敗，就發 Webhook 通知。",
        "points": [
            "依每個監控項目的時區解讀 cron 排程",
            "通知送不出去會自動重試，每次嘗試都留紀錄",
            "時間邏輯全部可注入，測試用假時鐘快轉，不用等真實時間",
        ],
        "tech": ["ASP.NET Core Web API", ".NET 10", "EF Core", "SQLite"],
        "tests": "71 個自動化測試",
        "related": [("錯誤通知信一年沒響過，對帳檔卻已經 9 天沒產生", "silent-job-heartbeat/")],
    },
    {
        "group": 1,
        "title": "SSL 憑證到期監控",
        "repo": "CertSentinel",
        "lead": "常駐在 Windows 伺服器上的服務，定期檢查網站憑證，快到期、已過期或連不上時寄信通知。",
        "points": [
            "狀態惡化、連續無法檢查、恢復正常時寄信；嚴重狀態持續期間每 24 小時提醒一次",
            "命令列工具管理監控清單、查詢狀態與歷史，支援 JSON 輸出",
            "日誌寫入 Windows 事件檢視器",
        ],
        "tech": [".NET 9 Worker Service", "SQLite"],
        "tests": "201 個測試案例",
        "related": [("設了自動續期，也要每天檢查一次實際送出的憑證", "tls-cert-expiry-check/")],
    },
    {
        "group": 2,
        "title": "多使用者個人展示與管理平台",
        "repo": "personal_manager",
        "img": "personal-manager.jpg",
        "alt": "管理後台儀表板：待審留言、草稿、待辦、最近 7 天工時與近期行程",
        "lead": "每位使用者有一個公開頁面，以及管理這些內容和個人待辦、行事曆、工時追蹤的後台。",
        "points": [
            "公開頁面：作品集、文章、留言板（審核後公開）、公開行事曆",
            "後台：區塊式作品編輯器、文章編輯器、行事曆、待辦、工時計時與統計",
            "深淺色模式，手機版可用",
        ],
        "tech": [".NET Web API", "EF Core", "Vue 3 + TypeScript"],
    },
]

WORKS_CSS = """
.wide{width:min(1040px,100% - 40px);margin-inline:auto}
.intro{color:var(--mute);max-width:46em}
.group{margin-top:2.6rem}
.group h2{font-family:var(--hand);font-size:1.5rem;margin:0 0 .2rem}
.group .sub{color:var(--mute);margin:0 0 1.2rem;font-size:.95rem}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,440px),1fr));gap:22px}
.card{border:1px solid rgb(var(--edge-rgb) / .25);border-radius:12px;overflow:hidden;background:var(--white);display:flex;flex-direction:column;min-width:0}
.card figure{margin:0;aspect-ratio:16/10;overflow:hidden;background:var(--pane);border-bottom:1px solid rgb(var(--edge-rgb) / .2)}
.card figure img{width:100%;height:100%;object-fit:cover;object-position:top left;display:block}
.card .body{padding:18px 20px 20px;display:flex;flex-direction:column;gap:.6rem;flex:1}
.card h3{margin:0;font-size:1.15rem;line-height:1.5}
.card h3 small{display:block;font-family:var(--mono);font-weight:400;font-size:.8rem;color:var(--mute)}
.card p{margin:0}
.card ul{margin:0;padding-left:1.2em}
.card li{margin:.15rem 0}
.card .tags{display:flex;flex-wrap:wrap;gap:6px;padding:0;margin:0;list-style:none}
.card .tags li{font-size:.8rem;padding:1px 9px;border-radius:999px;background:rgb(var(--pane-rgb) / .9);color:var(--ink);margin:0}
.meta{font-size:.88rem;color:var(--mute)}
.links{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:.95rem;margin-top:auto;padding-top:.4rem}
.related{font-size:.9rem}
.related a{display:inline}
.cta{margin:3rem 0 1rem;padding:20px 22px;border-left:4px solid var(--amber);background:rgb(var(--amber-rgb) / .08);border-radius:0 10px 10px 0}
"""


def esc(s: str) -> str:
    return html.escape(s, quote=True)


def card(w: dict) -> str:
    out = ['<article class="card">']
    if w.get("img"):
        out.append(f'<figure><img src="img/{w["img"]}" alt="{esc(w["alt"])}" loading="lazy" width="960" height="600"></figure>')
    out.append('<div class="body">')
    out.append(f'<h3>{esc(w["title"])}<small>{esc(w["repo"])}</small></h3>')
    out.append(f'<p>{esc(w["lead"])}</p>')
    out.append("<ul>" + "".join(f"<li>{esc(p)}</li>" for p in w["points"]) + "</ul>")
    out.append('<ul class="tags" aria-label="使用技術">' + "".join(f"<li>{esc(t)}</li>" for t in w["tech"]) + "</ul>")
    if w.get("tests"):
        out.append(f'<p class="meta">測試：{esc(w["tests"])}（數字取自 repo 說明）</p>')
    if w.get("related"):
        links = "、".join(f'<a href="{BLOG}{slug}">{esc(t)}</a>' for t, slug in w["related"])
        out.append(f'<p class="related">相關文章：{links}</p>')
    links = [f'<a href="{GH}{w["repo"]}" target="_blank" rel="noopener">原始碼與說明</a>']
    if w.get("demo"):
        links.append(f'<a href="{w["demo"]}" target="_blank" rel="noopener">線上試用</a>')
    out.append('<p class="links">' + "".join(links) + "</p>")
    out.append("</div></article>")
    return "\n".join(out)


def main() -> None:
    src = (ROOT / "blog/index.html").read_text(encoding="utf-8")
    head = src[: src.index("</style>")]
    # 拿掉程式碼上色的樣式（作品頁用不到）
    head = re.sub(r"\npre \{ line-height: 125%; \}.*", "", head, flags=re.S)
    title = "作品｜問達工作室"
    desc = "問達工作室的自主專案：店家業務系統、排程與憑證監控、個人展示平台，原始碼都公開在 GitHub。"
    head = re.sub(r"<title>.*?</title>", f"<title>{title}</title>", head)
    head = re.sub(r'(<meta name="description" content=")[^"]*', rf"\g<1>{desc}", head)
    head = re.sub(r'(<meta property="og:title" content=")[^"]*', rf"\g<1>{title}", head)
    head = re.sub(r'(<meta property="og:description" content=")[^"]*', rf"\g<1>{desc}", head)
    head += WORKS_CSS + "</style>\n</head>\n"

    src_header = src[src.index("<header"): src.index("</header>") + len("</header>")]
    if '<a href="../works/">作品</a>' in src_header:
        header = src_header.replace('<a href="../works/">作品</a>', '<a href="../works/" aria-current="page">作品</a>')
    else:
        header = src_header.replace('<a href="../blog/">文章</a>', '<a href="../blog/">文章</a><a href="../works/" aria-current="page">作品</a>')

    body = [header, '<main class="wide">', "<h1>作品</h1>",
            '<p class="intro">下面是我自己做的專案。情境與資料都是模擬的，不是客戶案件。'
            "原始碼都公開在 GitHub，可以直接看程式、測試與設計文件。"
            "開發時用 AI Agent 加速實作，架構、模組切分與驗收由我負責。</p>"]
    for gi, (name, sub) in enumerate(GROUPS):
        items = [w for w in WORKS if w["group"] == gi]
        if not items:
            continue
        body.append(f'<section class="group"><h2>{esc(name)}</h2>')
        if sub:
            body.append(f'<p class="sub">{esc(sub)}</p>')
        body.append('<div class="grid">' + "\n".join(card(w) for w in items) + "</div></section>")
    body.append('<div class="cta"><p>手上有一套沒人說得清楚、或最近常出問題的系統？'
                '<a href="../#contact">先預約一次診斷</a>，我把原因找出來，再告訴你要改哪裡、要多少工時。</p></div>')
    body.append("</main>")

    foot = src[src.index("<footer"):].replace('<footer class="wrap">', '<footer class="wide">', 1)
    page = head + "<body>\n" + "\n".join(body) + "\n" + foot
    out = ROOT / "works/index.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(page, encoding="utf-8")
    print(f"已產生 {out.relative_to(ROOT)}，共 {len(WORKS)} 件作品")


if __name__ == "__main__":
    main()
