---
title: 時段額滿、電話沒填、資料庫逾時，畫面上都是「發生錯誤，請稍後再試」：API 錯誤統一格式，畫面和 log 用同一個編號對上
date: 2026-12-11
category: 開發實作
summary: 前端只會顯示「發生錯誤」，工程師在 log 裡也找不到是哪一筆。這篇用一個示範的預約 API，把錯誤分成三種、統一成 problem+json 並帶上錯誤代碼與追蹤編號，前端用同一個函式處理，使用者回報的編號可以直接在 log 裡找到那一筆。文中 C# 與 JavaScript 都實際執行過。
---

櫃台轉來一則客人的回報：「線上預約按了好幾次，一直跳『發生錯誤，請稍後再試』。」

工程師打開伺服器的 log，當天有幾十筆錯誤，每一筆都是紅色的 `fail`。有的是「時段已滿」，有的是資料庫逾時，客人記不得自己是幾點按的，也說不出是哪個時段。看了半小時，還是對不上是哪一筆。

同一週還有另一則回報：「查詢預約的頁面，時段那裡顯示 undefined。」

這兩個問題的原因是同一個：**這套 API 出錯時，每一支各自決定要回什麼，前端只好全部當成同一種錯誤。** 這篇示範怎麼把錯誤回應統一成一種格式，讓畫面顯示看得懂的原因，讓工程師用一個編號就找到 log 裡的那一筆。

以下的系統、時段、姓名、電話、主機名稱與帳號都是虛構的示範情境。文中的 C# 在 Ubuntu 24.04、.NET SDK 8.0.134 實際執行過，前端程式用 Node.js 22 執行，輸出與文中相同。

## 先看現在的 API 回了什麼

示範的預約 API 有兩支：新增預約（`POST /api/bookings`）與查詢預約（`GET /api/bookings/{id}`）。舊寫法節錄如下：

```csharp
app.MapPost("/api/bookings", (BookingRequest req) =>
{
    if (string.IsNullOrWhiteSpace(req.Phone))
        return Results.BadRequest("電話必填");
    if (Store.IsFull(req.Slot))
        throw new Exception("時段已滿");
    var id = Store.Save(req);
    return Results.Ok(new { success = true, id });
});

app.MapGet("/api/bookings/{id:int}", (int id) =>
{
    var b = Store.Find(id);
    if (b is null)
        return Results.Ok(new { success = false, msg = "查無資料" });
    return Results.Ok(new { success = true, data = b });
});
```

示範程式裡，`2026-12-20 10:00` 這個時段已經額滿；`13:00` 會模擬資料庫逾時，丟出 `TimeoutException`。用 `curl -i` 打四種失敗的情況（只列出狀態列、`Content-Type` 或 `Content-Length` 與內容；送出的請求改用中文標示）：

```text
== 沒填電話
HTTP/1.1 400 Bad Request
Content-Type: application/json; charset=utf-8
"電話必填"
== 時段已滿
HTTP/1.1 500 Internal Server Error
Content-Length: 0
== 資料庫逾時
HTTP/1.1 500 Internal Server Error
Content-Length: 0
== 查無預約
HTTP/1.1 200 OK
Content-Type: application/json; charset=utf-8
{"success":false,"msg":"查無資料"}
```

四種失敗，三種長相：一個 JSON 字串、兩個空白的 500、一個「成功的」200。前端的寫法很常見，只要不是 2xx 就顯示同一句話：

```javascript
async function saveOld(body) {
  try {
    const res = await fetch(`${API}/bookings`, json(body));
    if (!res.ok) throw new Error();
    const data = await res.json();
    return `預約成功，編號 ${data.id}`;
  } catch {
    return "發生錯誤，請稍後再試";
  }
}
```

查詢預約的 `loadOld` 寫法相同，成功時顯示 `預約時段：${data.data?.slot}`。用 Node.js 執行，模擬畫面上會出現的文字：

```text
$ node client.mjs old
沒填電話　　→ 發生錯誤，請稍後再試
時段已滿　　→ 發生錯誤，請稍後再試
資料庫逾時　→ 發生錯誤，請稍後再試
查無預約　　→ 預約時段：undefined
```

問題一次看清楚：

1. **使用者自己能修的錯，也只看到「發生錯誤」。** 沒填電話、時段額滿，明明換個輸入就好，客人卻只能一直重按。
2. **錯誤藏在 200 裡，前端當成成功。** 查無預約回的是 200，前端照成功的路徑走，畫面就出現 `undefined`。
3. **業務規則被當成系統錯誤。** 「時段已滿」是正常會發生的事，卻用 `throw new Exception` 變成 500，log 裡記成 `fail`，真正的資料庫逾時被淹沒在一堆「時段已滿」裡。
4. **log 有編號，但前端拿不到。** 伺服器的 log 每一筆都有 Request id，回應裡卻什麼都沒帶，使用者沒有東西可以回報。

還有一個順帶的風險：如果正式機的環境變數誤設成 `Development`，ASP.NET Core 會把例外的完整內容回給前端。實際把示範程式切到 `Development` 再打一次：

```text
HTTP/1.1 500 Internal Server Error
Content-Type: text/plain; charset=utf-8

System.TimeoutException: 資料庫連線逾時（Server=db.example.test;User Id=booking_app）
   at Store.Save(BookingRequest req) in /home/claude/demo/BookingApi/Program.cs:line 141
```

主機名稱、資料庫帳號、程式路徑全部送到瀏覽器。錯誤訊息要給使用者看的部分和給工程師看的部分，必須分開。

## 先把錯誤分成三種

統一格式之前，先決定「誰要處理這個錯誤」。依處理的人分成三種：

| 種類（例子） | 狀態碼 | 畫面 | log |
| --- | --- | --- | --- |
| 輸入錯誤（電話沒填） | 400 | 欄位與改法 | 不記 |
| 業務規則（額滿、查無資料） | 404、409 | 原因與下一步 | warn |
| 未預期（資料庫逾時） | 500 | 通用訊息＋編號 | fail＋完整例外 |

前兩種是使用者自己可以處理的，畫面要說清楚原因；第三種只有工程師能處理，畫面不透露細節，只給一個編號，讓使用者回報時有東西可以給。

## 格式：problem+json，加上 code 與 traceId

錯誤回應的格式不用自己發明。HTTP API 的錯誤格式有一份標準，RFC 9457（Problem Details for HTTP APIs，取代先前的 RFC 7807），`Content-Type` 是 `application/problem+json`，基本欄位是 `type`、`title`、`status`、`detail`、`instance`，也允許加上自己的欄位。ASP.NET Core 內建支援這個格式。

在標準欄位之外，再加兩個欄位：

- **`code`**：給程式判斷用的錯誤代碼，例如 `SLOT_FULL`。前端判斷要顯示什麼、要不要讓使用者重試，都看這個，不去比對 `title` 的文字。
- **`traceId`**：這次請求的追蹤編號，和伺服器 log 裡記的是同一個值。

## 後端：ASP.NET Core 8 的做法

設定只有幾行：

```csharp
// .NET 8 的 ExceptionHandlerMiddleware 會先把每個例外記成 fail，業務錯誤也一樣；改由下面的 handler 統一記
builder.Logging.AddFilter("Microsoft.AspNetCore.Diagnostics.ExceptionHandlerMiddleware", LogLevel.None);
builder.Services.AddProblemDetails(o => o.CustomizeProblemDetails = ctx =>
{
    ctx.ProblemDetails.Extensions["traceId"] = Activity.Current?.Id ?? ctx.HttpContext.TraceIdentifier;
    ctx.ProblemDetails.Extensions.TryAdd("code", $"HTTP_{ctx.ProblemDetails.Status}");
});
builder.Services.AddExceptionHandler<ApiExceptionHandler>();

var app = builder.Build();
app.UseExceptionHandler();
app.UseStatusCodePages();
```

- `AddProblemDetails` 讓錯誤回應用 problem+json。`CustomizeProblemDetails` 會套用到每一個經過它產生的錯誤回應，在這裡補上 `traceId`，沒有 `code` 的補一個 `HTTP_狀態碼`。實際執行確認：例外、`Results.ValidationProblem`、`Results.Problem`、找不到路由的 404，四種回應都帶得到這兩個欄位。
- `UseExceptionHandler` 接住所有沒處理的例外，交給下面的 `ApiExceptionHandler`。
- `UseStatusCodePages` 讓「找不到路由」這類沒有內容的錯誤回應，也輸出 problem+json。
- 第一行的 log 過濾是實際執行後才加的：在 .NET 8，`ExceptionHandlerMiddleware` 會先把每個例外記一筆 `fail`（含完整堆疊），就算之後被 handler 處理掉也一樣，「時段已滿」又會變回滿版紅字。關掉它之後，例外一律由 handler 記，這篇只在 .NET 8 驗證過這個行為。

業務錯誤用一個自訂例外表示，帶著錯誤代碼、狀態碼與要給使用者看的訊息：

```csharp
// 可預期的業務錯誤：帶錯誤代碼與要回給使用者的訊息
public class AppException(string code, int status, string message) : Exception(message)
{
    public string Code { get; } = code;
    public int Status { get; } = status;
}
```

handler 把兩種例外分開：業務錯誤記 `warn`、訊息照實回給前端；其他例外記 `fail` 與完整例外，回給前端的只有通用訊息。

```csharp
// 所有沒被接住的例外都會來到這裡：記 log、轉成 problem+json
sealed class ApiExceptionHandler(IProblemDetailsService problems, ILogger<ApiExceptionHandler> logger)
    : IExceptionHandler
{
    public async ValueTask<bool> TryHandleAsync(HttpContext http, Exception ex, CancellationToken ct)
    {
        var traceId = Activity.Current?.Id ?? http.TraceIdentifier;
        var problem = new ProblemDetails();

        if (ex is AppException app)
        {
            logger.LogWarning("業務錯誤 code={Code} traceId={TraceId} {Method} {Path}",
                app.Code, traceId, http.Request.Method, http.Request.Path);
            problem.Status = app.Status;
            problem.Title = app.Message;
            problem.Extensions["code"] = app.Code;
        }
        else
        {
            logger.LogError(ex, "未預期錯誤 code=INTERNAL_ERROR traceId={TraceId} {Method} {Path}",
                traceId, http.Request.Method, http.Request.Path);
            problem.Status = StatusCodes.Status500InternalServerError;
            problem.Title = "系統發生未預期的錯誤";   // 不把 ex.Message 回給前端
            problem.Extensions["code"] = "INTERNAL_ERROR";
        }

        http.Response.StatusCode = problem.Status.Value;
        return await problems.TryWriteAsync(new ProblemDetailsContext
        {
            HttpContext = http,
            ProblemDetails = problem,
            Exception = ex,
        });
    }
}
```

log 裡的 `traceId` 和回應裡的 `traceId` 用同一個算法取得，所以兩邊一定對得上。這次執行時 `Activity.Current` 有值，拿到的是 W3C Trace Context 格式：`00-<32 碼 trace-id>-<16 碼 span-id>-<旗標>`。

兩支 API 改成這樣：

```csharp
app.MapPost("/api/bookings", (BookingRequest req) =>
{
    if (string.IsNullOrWhiteSpace(req.Phone))
        return Results.ValidationProblem(
            new Dictionary<string, string[]> { ["phone"] = ["電話必填"] },
            title: "輸入資料有誤",
            extensions: new Dictionary<string, object?> { ["code"] = "VALIDATION_FAILED" });
    if (Store.IsFull(req.Slot))
        throw new AppException("SLOT_FULL", StatusCodes.Status409Conflict, "這個時段已經額滿，請改選其他時段");
    var id = Store.Save(req);
    return Results.Ok(new { id });
});

app.MapGet("/api/bookings/{id:int}", (int id) =>
{
    var b = Store.Find(id)
        ?? throw new AppException("BOOKING_NOT_FOUND", StatusCodes.Status404NotFound, "找不到這筆預約");
    return Results.Ok(b);
});
```

成功的回應也順便拿掉 `success` 欄位：成功與否只看狀態碼，不會再出現「200 但其實失敗」。業務錯誤用例外丟出來，好處是深層的服務程式碼也能直接丟，不用一層一層把結果傳回端點；如果團隊偏好不用例外表示業務錯誤，在端點直接 `return Results.Problem(...)` 也可以，實際執行確認一樣會帶上 `traceId`。

整個錯誤的流向：

```mermaid caption="錯誤從後端到使用者、再回到工程師手上的路徑：回應和 log 帶同一個 traceId"
flowchart TB
    R["API 收到請求"] --> Q{"發生什麼事？"}
    Q -- "AppException" --> B["404／409 problem+json<br/>code＋title"]
    Q -- "輸入有誤" --> V["400 problem+json<br/>errors 列出欄位"]
    Q -- "其他例外" --> E["500 problem+json<br/>只有通用訊息"]
    B --> LW["log：warn<br/>code＋traceId"]
    E --> LF["log：fail<br/>traceId＋完整例外"]
    B --> F["前端 callApi<br/>依 code／status 決定文字"]
    V --> F
    E --> F
    F --> U["使用者看到原因<br/>或錯誤編號"]
    U -. "回報編號" .-> G["工程師 grep 編號"]
    G -.-> LF
    style E fill:#F6D5CF,stroke:#B03A2E
    style LF fill:#F6D5CF,stroke:#B03A2E
    style G fill:#DCEAE7,stroke:#2F7F78
```

同樣四種情況再打一次：

```figure caption="實際執行結果：四種失敗都回 application/problem+json，業務錯誤與未預期錯誤都帶 code 與 traceId，500 的內容不含例外訊息" width="720"
<div style="font-family:var(--mono);font-size:13px;line-height:1.75;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD">== 沒填電話</div>
<div style="color:#fff">HTTP/1.1 400 Bad Request　<span style="color:#8FA3AD">application/problem+json</span></div>
<div style="white-space:pre-wrap;word-break:break-all">{"type":"https://tools.ietf.org/html/rfc9110#section-15.5.1","title":"輸入資料有誤","status":400,"errors":{"phone":["電話必填"]},<span style="color:#E9B85C">"code":"VALIDATION_FAILED"</span>,"traceId":"00-927a1be013f13cd6e43e5cc5ed67d3ce-db31f395eea85f91-00"}</div>
<div style="height:8px"></div>
<div style="color:#8FA3AD">== 時段已滿</div>
<div style="color:#fff">HTTP/1.1 409 Conflict　<span style="color:#8FA3AD">application/problem+json</span></div>
<div style="white-space:pre-wrap;word-break:break-all">{"type":"https://tools.ietf.org/html/rfc9110#section-15.5.10","title":"這個時段已經額滿，請改選其他時段","status":409,<span style="color:#E9B85C">"code":"SLOT_FULL"</span>,"traceId":"00-bbdcd7b6ef822a553ee9c6027a9a0bae-dfc0d88083dde24f-00"}</div>
<div style="height:8px"></div>
<div style="color:#8FA3AD">== 資料庫逾時</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px">
<div style="color:#fff">HTTP/1.1 500 Internal Server Error　<span style="color:#C9D6DB">application/problem+json</span></div>
<div style="white-space:pre-wrap;word-break:break-all;color:#fff">{"type":"https://tools.ietf.org/html/rfc9110#section-15.6.1","title":"系統發生未預期的錯誤","status":500,<span style="color:#FFD08A">"code":"INTERNAL_ERROR"</span>,"traceId":"00-908cb2b405e2874971fb6016464317fc-fc1f6f5c5fa2f278-00"}</div>
</div>
<div style="height:8px"></div>
<div style="color:#8FA3AD">== 查無預約</div>
<div style="color:#fff">HTTP/1.1 404 Not Found　<span style="color:#8FA3AD">application/problem+json</span></div>
<div style="white-space:pre-wrap;word-break:break-all">{"type":"https://tools.ietf.org/html/rfc9110#section-15.5.5","title":"找不到這筆預約","status":404,<span style="color:#E9B85C">"code":"BOOKING_NOT_FOUND"</span>,"traceId":"00-df5446b2beeac62789c7463da8ec7c44-2c22a3ed09ab2c82-00"}</div>
</div>
```

（圖中把 `curl -i` 輸出的狀態列與 `Content-Type` 併成一行，JSON 太長的地方自動換行，內容與實際輸出相同。）

`type` 欄位是 ASP.NET Core 依狀態碼自動填入的 HTTP 規格章節網址，沒有特別設定。

## 前端：所有 API 呼叫都經過同一個函式

後端格式統一之後，前端只要一個函式就能處理所有錯誤：

```javascript
async function callApi(path, options) {
  const res = await fetch(`${API}${path}`, options);
  if (res.ok) return { ok: true, data: await res.json() };

  const type = res.headers.get("content-type") ?? "";
  const problem = type.includes("application/problem+json")
    ? await res.json()
    : { status: res.status }; // 不是我們的格式（例如閘道器回的 502 頁面）
  return { ok: false, problem, message: toMessage(problem) };
}

function toMessage(p) {
  if (p.errors) return Object.values(p.errors).flat().join("、");
  if (p.status >= 500 || !p.code) {
    // W3C 格式 00-<trace-id>-<span-id>-<flags>，取中間的 trace-id；不是這個格式就整串顯示
    const id = p.traceId?.split("-")[1] ?? p.traceId;
    return id
      ? `系統發生錯誤，請稍後再試。若持續發生，請提供錯誤編號 ${id}`
      : `系統暫時無法連線（HTTP ${p.status}），請稍後再試`;
  }
  return p.title;
}
```

有一個地方要特別處理：**錯誤不一定是你的 API 回的。** API 前面如果有反向代理或閘道器，後端程式掛掉時，回來的可能是一頁 HTML 的 502。所以先看 `Content-Type`，不是 problem+json 就不要 `res.json()`，改顯示「暫時無法連線」。

執行結果，先打正常的 API，再打一個只會回 HTML 502 的示範閘道器：

```text
$ node client.mjs new
沒填電話　　→ 電話必填
時段已滿　　→ 這個時段已經額滿，請改選其他時段
資料庫逾時　→ 系統發生錯誤，請稍後再試。若持續發生，請提供錯誤編號 3893e6001354fa5c99a6beaeac434b73
查無預約　　→ 找不到這筆預約

$ node client.mjs new http://127.0.0.1:5091/api
沒填電話　　→ 系統暫時無法連線（HTTP 502），請稍後再試
時段已滿　　→ 系統暫時無法連線（HTTP 502），請稍後再試
資料庫逾時　→ 系統暫時無法連線（HTTP 502），請稍後再試
查無預約　　→ 系統暫時無法連線（HTTP 502），請稍後再試
```

放到畫面上，前後的差別是這樣：

```figure caption="示意畫面：同一個「時段已滿」與「資料庫逾時」，改之前兩個都是同一句話；改之後，前者告訴使用者怎麼做，後者給一個可以回報的編號" width="720"
<div style="font-family:var(--sans);display:flex;flex-wrap:wrap;gap:18px;justify-content:center;padding:8px 0;color:#1B2B3A">
<div style="flex:1 1 300px;max-width:330px">
<div style="font-size:14px;color:#5A6B75;margin-bottom:8px;text-align:center">改之前（兩種情況都一樣）</div>
<div style="border:1px solid #C9D3D8;border-radius:12px;padding:18px 20px;background:#fff;box-shadow:0 2px 8px rgba(27,43,58,.08)">
<div style="font-weight:700;font-size:16px;margin-bottom:8px;color:#B03A2E">預約失敗</div>
<div style="font-size:15px;line-height:1.7">發生錯誤，請稍後再試</div>
<div style="margin-top:16px;text-align:right"><span style="display:inline-block;padding:6px 18px;border-radius:6px;background:#1B2B3A;color:#fff;font-size:14px">確定</span></div>
</div>
</div>
<div style="flex:1 1 300px;max-width:330px;display:flex;flex-direction:column;gap:12px">
<div style="font-size:14px;color:#5A6B75;text-align:center">改之後</div>
<div style="border:1px solid #C9D3D8;border-left:4px solid #C9861F;border-radius:12px;padding:14px 18px;background:#fff;box-shadow:0 2px 8px rgba(27,43,58,.08)">
<div style="font-weight:700;font-size:15px;margin-bottom:4px">時段已滿（409 SLOT_FULL）</div>
<div style="font-size:15px;line-height:1.7">這個時段已經額滿，請改選其他時段</div>
<div style="margin-top:10px;text-align:right"><span style="display:inline-block;padding:5px 14px;border-radius:6px;background:#2F7F78;color:#fff;font-size:14px">改選時段</span></div>
</div>
<div style="border:1px solid #C9D3D8;border-left:4px solid #B03A2E;border-radius:12px;padding:14px 18px;background:#fff;box-shadow:0 2px 8px rgba(27,43,58,.08)">
<div style="font-weight:700;font-size:15px;margin-bottom:4px">資料庫逾時（500 INTERNAL_ERROR）</div>
<div style="font-size:15px;line-height:1.7">系統發生錯誤，請稍後再試。若持續發生，請提供錯誤編號</div>
<div style="font-family:var(--mono);font-size:12.5px;background:#F1F5F6;border-radius:6px;padding:6px 8px;margin-top:6px;word-break:break-all">3893e6001354fa5c99a6beaeac434b73</div>
<div style="margin-top:10px;text-align:right"><span style="display:inline-block;padding:5px 14px;border-radius:6px;border:1px solid #1B2B3A;color:#1B2B3A;font-size:14px">複製編號</span></div>
</div>
</div>
</div>
```

（示意畫面裡的文字取自上面的執行結果；括號裡的狀態碼與代碼只是為了說明而標上，實際畫面不需要顯示給使用者。）

## 從錯誤編號找到那一筆

客人截圖或抄下錯誤編號，工程師直接拿去搜 log：

```text
$ grep 3893e6001354fa5c99a6beaeac434b73 app.log
09:06:27 fail: ApiExceptionHandler[0] 未預期錯誤 code=INTERNAL_ERROR traceId=00-3893e6001354fa5c99a6beaeac434b73-e149dfb76d2e43fe-00 POST /api/bookings System.TimeoutException: 資料庫連線逾時（Server=db.example.test;User Id=booking_app）
    at Store.Save(BookingRequest req) in /home/claude/demo/BookingApi/Program.cs:line 146
    at Program.<>c.<<Main>$>b__0_8(BookingRequest req) in /home/claude/demo/BookingApi/Program.cs:line 76
```

（示範用的 log 設定把整筆例外輸出在同一行，這裡為了閱讀，把堆疊從 `at` 處換行，只列前兩層。）

一筆就找到：哪一支 API、什麼例外、發生在哪一行。完整的例外訊息只留在伺服器上，前端從頭到尾看不到。

`code` 統一之後還有一個用途：**統計哪一種錯誤最常發生。** 把示範程式多打幾次之後：

```text
$ grep -oE 'code=[A-Z_]+' app.log | sort | uniq -c | sort -rn
      7 code=SLOT_FULL
      4 code=BOOKING_NOT_FOUND
      2 code=INTERNAL_ERROR
```

如果正式環境裡 `SLOT_FULL` 一直排第一，那可能不是程式的問題，而是值得回頭問：時段是不是開太少，或是畫面上能不能先把額滿的時段標出來。輸入錯誤（`VALIDATION_FAILED`）在這個示範裡沒有寫進 log，要統計的話，在回傳前加一行 log 即可。

## 舊系統怎麼改：先讓前端兩種都看得懂

如果系統已經上線，前端也已經依賴「200 + `success:false`」的寫法，一次全改會讓舊畫面壞掉。比較安全的順序：

1. **先加 `UseExceptionHandler` 與 handler，不動任何端點。** 原本空白的 500 立刻變成 problem+json、帶 `traceId`，log 也開始有編號可以查。
2. **前端加上 `callApi`，同時看得懂新舊兩種格式。** 舊格式（`success:false`）先照舊處理，新格式走 `toMessage`。
3. **逐支改端點。** 把「200 + `success:false`」改成 404、409，把 `throw new Exception("時段已滿")` 改成 `AppException`；每改一支，就用 `curl` 確認狀態碼和 `code`，也確認前端畫面。
4. **錯誤代碼列成一張表。** 放在 API 文件裡，前後端用同一份；新增錯誤時先加代碼，再寫程式。

## 結論

前端只會說「發生錯誤」，通常不是前端偷懶，而是後端的錯誤回應沒有規則，前端沒辦法分辨。這次的做法：

- **先依「誰要處理」把錯誤分三種。** 輸入錯誤與業務規則讓使用者看到原因；未預期的錯誤只給編號。
- **格式用 problem+json，加上 `code` 與 `traceId`。** 前端看 `code` 決定顯示，不比對文字；`traceId` 讓畫面和 log 對得上。
- **錯誤不要藏在 200 裡。** 成功與否只看狀態碼。
- **500 不回傳例外內容。** 完整例外只留在伺服器的 log。
- **前端只用一個函式處理錯誤，而且先看 `Content-Type`。** 閘道器回的 HTML 錯誤頁也不會讓畫面壞掉。

如果你的系統也是使用者回報「發生錯誤」、工程師卻找不到是哪一筆，問達工作室可以先幫你盤點現有 API 的錯誤回應，再排出一個不會弄壞舊畫面的修改順序。

> 本文的 C# 程式（舊寫法、新寫法、`ApiExceptionHandler`、`Development` 環境的錯誤回應）都在 Ubuntu 24.04、.NET SDK 8.0.134 實際執行過，前端的 `callApi` 與 `toMessage` 用 Node.js 22 執行，示範閘道器是本機一支只回 HTML 502 的小程式；文中的 `curl`、`node`、`grep` 輸出都與實際輸出相同，每次執行的 `traceId` 不同，執行結果圖是把終端機輸出重排成圖片。示範程式用參數切換新舊寫法，文中只節錄相關部分；`ExceptionHandlerMiddleware` 重複記錄例外的行為只在 .NET 8 驗證，其他版本沒有執行。RFC 9457 的欄位說明依標準文件。示意畫面是依執行結果畫的示意圖，不是任何實際系統的截圖。
