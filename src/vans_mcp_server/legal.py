"""Public homepage, privacy policy and terms pages, linked from the Google OAuth consent screen."""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import HTMLResponse

_UPDATED = "2026-12-03"

_STYLE = """
body { font-family: system-ui, sans-serif; max-width: 46rem; margin: 2rem auto;
       padding: 0 1rem; line-height: 1.7; color: #222; }
h1 { font-size: 1.6rem; } h2 { font-size: 1.2rem; margin-top: 2rem; }
footer { margin-top: 3rem; font-size: .9rem; color: #666; }
"""


def _page(title: str, body: str, *, show_updated: bool = True) -> HTMLResponse:
    updated = f"<p>最後更新：{_UPDATED}</p>" if show_updated else ""
    return HTMLResponse(
        f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} - Vans MCP Server</title>
<style>{_STYLE}</style>
</head>
<body>
<h1>{title}</h1>
{updated}
{body}
<footer><a href="/privacy">隱私權政策</a> · <a href="/terms">服務條款</a></footer>
</body>
</html>
"""
    )


_PRIVACY_BODY = """
<p>Vans MCP Server（以下稱「本服務」，網址 mcp.vanscoding.com）是 Vans Coding 課程的教學服務。
學生的 AI agent 透過 MCP 工具，使用學生自己的 Google Calendar、Gmail、Google Tasks 和 Discord。
本政策說明本服務收集哪些資料，以及如何使用這些資料。</p>

<h2>1. 本服務收集的資料</h2>
<ul>
<li>課程帳號編號：由 Vans Coding Router 的 API 金鑰驗證取得，用來分辨使用者。</li>
<li>Google 授權權杖：使用者連結 Google 帳號時，本服務儲存 access token、refresh token、
授權範圍和 Google 帳號編號。權杖在資料庫中加密儲存。</li>
<li>Discord bot 權杖：使用者連結 Discord 時提供，在資料庫中加密儲存。</li>
<li>使用紀錄：工具名稱、成功或失敗、回應時間和時間戳記。使用紀錄不包含郵件、行事曆或工作的內容。</li>
</ul>

<h2>2. 本服務如何使用 Google 使用者資料</h2>
<p>本服務只在使用者的 AI agent 呼叫工具時，存取使用者自己的 Google 資料：</p>
<ul>
<li>Google Calendar：讀取、建立、修改和刪除使用者主要日曆上的活動。</li>
<li>Gmail：只在使用者要求並同意後，代替使用者寄信。本服務不讀取、不搜尋、也不整理使用者的郵件。</li>
<li>Google Tasks：讀取、建立、修改和刪除工作。</li>
</ul>
<p>工具的結果只傳回給發出這次呼叫的使用者自己的 AI agent。本服務不儲存郵件、行事曆活動或工作的內容。</p>

<h2>3. Limited Use（有限使用）聲明</h2>
<p>Vans MCP Server's use and transfer to any other app of information received from Google APIs
will adhere to the
<a href="https://developers.google.com/terms/api-services-user-data-policy">Google API Services User Data Policy</a>,
including the Limited Use requirements.</p>
<p>本服務使用和傳送從 Google API 收到的資訊時，遵守 Google API 服務使用者資料政策，包含有限使用的規定：</p>
<ul>
<li>只把 Google 使用者資料用在使用者看得到的工具功能上。</li>
<li>不販售 Google 使用者資料。</li>
<li>不把 Google 使用者資料用在廣告上。</li>
<li>不使用 Google 使用者資料訓練通用的 AI 或機器學習模型。</li>
<li>除非使用者同意、法律要求或安全需要，否則不讓任何人閱讀 Google 使用者資料。</li>
</ul>

<h2>4. 資料分享</h2>
<p>本服務不把使用者資料分享給第三方。本服務的主機（Fly.io）和資料庫（Neon）只用來執行本服務。</p>

<h2>5. 資料保存與刪除</h2>
<ul>
<li>授權權杖保存到使用者取消連結為止。</li>
<li>使用者可以在 <a href="https://myaccount.google.com/permissions">Google 帳戶的第三方存取權頁面</a>
隨時移除本服務的存取權。</li>
<li>要刪除本服務儲存的權杖和使用紀錄，請聯絡你的課程老師。我們會在 30 天內刪除。</li>
</ul>

<h2>6. 安全</h2>
<p>本服務只接受 HTTPS 連線。授權權杖在資料庫中加密儲存。只有經過 API 金鑰驗證的使用者可以呼叫工具。</p>

<h2>7. 政策變更</h2>
<p>本政策變更時，我們會更新這個頁面和上方的「最後更新」日期。</p>

<h2>8. 聯絡方式</h2>
<p>有任何問題，請聯絡你的課程老師，或寄信到 Google 授權同意畫面上的支援電子郵件。</p>
"""


_TERMS_BODY = """
<p>使用 Vans MCP Server（以下稱「本服務」，網址 mcp.vanscoding.com）時，你同意以下條款。</p>

<h2>1. 服務內容</h2>
<p>本服務是 Vans Coding 課程的教學工具。它讓你的 AI agent 透過 MCP 工具，使用你自己的
Google Calendar、Gmail、Google Tasks 和 Discord。</p>

<h2>2. 使用資格</h2>
<p>你必須有 Vans Coding Router 發給你的有效 API 金鑰。你只能連結你自己有權使用的帳號。</p>

<h2>3. 你的責任</h2>
<ul>
<li>保管好你的 API 金鑰，不要分享給別人。</li>
<li>你的 AI agent 用本服務做的動作，例如寄信、刪除活動、刪除工作，由你負責。</li>
<li>不要用本服務寄送垃圾郵件、騷擾別人，或做違法的事。</li>
</ul>

<h2>4. 服務的提供方式</h2>
<p>本服務依「現狀」提供，用於教學。我們不保證服務不會中斷，也不保證沒有錯誤。
請不要依賴本服務處理重要或緊急的事情。</p>

<h2>5. 停止使用</h2>
<p>你可以隨時取消連結 Google 或 Discord 帳號。你違反這些條款時，我們可以停用你的存取權。</p>

<h2>6. 隱私權</h2>
<p>本服務如何處理你的資料，請看<a href="/privacy">隱私權政策</a>。</p>

<h2>7. 條款變更</h2>
<p>條款變更時，我們會更新這個頁面和上方的「最後更新」日期。</p>
"""


_HOME_BODY = """
<p>Vans MCP Server（以下稱「本服務」，網址 mcp.vanscoding.com）是 Vans Coding 課程的教學服務。
學生的 AI agent 透過 MCP 工具，使用學生自己的帳號來規劃行程、管理待辦工作和通知別人。</p>

<h2>使用 Google 帳號的功能</h2>
<p>學生自己連結 Google 帳號以後，agent 只在學生要求時使用這些功能：</p>
<ul>
<li>Google Calendar：列出活動、找空閒時段，以及建立、修改和刪除主要日曆上的活動。
活動有邀請對象時，Google 會寄邀請信給他們。</li>
<li>Google Tasks：列出、建立、修改、完成和刪除工作。</li>
<li>Gmail：代替學生寄一封信。本服務不讀取、不搜尋、也不刪除學生的郵件。</li>
</ul>
<p>寄信、刪除活動、刪除工作和送出 Discord 訊息的工具，必須明確確認（confirm=true）才會執行。
沒有確認時，工具只回傳摘要，例如收件人和主旨，不做任何事。</p>

<h2>其他功能</h2>
<ul>
<li>Discord：用學生自己的 bot 讀取和送出頻道訊息。</li>
<li>網路搜尋、讀取網頁和產生圖片。</li>
<li>透過 VansPod，在學生自己的電腦上讀寫檔案和執行指令。</li>
</ul>

<h2>About (English)</h2>
<p>Vans MCP Server is a teaching tool for the Vans Coding course.
Each student connects their own Google account.
The student's AI agent then uses Google Calendar and Google Tasks, and sends email with Gmail.
The app cannot read, search, or delete the student's mail.
See the <a href="/privacy">privacy policy</a> and the <a href="/terms">terms of service</a>.</p>
"""


async def home(_request: Request) -> HTMLResponse:
    return _page("Vans MCP Server", _HOME_BODY, show_updated=False)


async def privacy(_request: Request) -> HTMLResponse:
    return _page("隱私權政策", _PRIVACY_BODY)


async def terms(_request: Request) -> HTMLResponse:
    return _page("服務條款", _TERMS_BODY)
