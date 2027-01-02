---
title: 200 筆付款通知有 14 筆驗簽失敗，13 筆是 ATM 轉帳：webhook 驗簽要用收到的原始內容，別把 JSON 轉成物件再轉回去
date: 2027-01-02
category: 自動化
summary: 一家網路商店接金流商的付款通知（webhook），驗過簽章就自動把訂單改成「已付款」。大部分訂單都正常，ATM 轉帳的訂單卻常常停在「待付款」。這篇用示範情境重現：程式先讓框架把 JSON 轉成物件，再序列化回字串算簽章，中文姓名被轉成 \uXXXX、撇號被轉成 \u0027，算出來的就不是金流商簽的那串位元組。文中比較三種寫法在六種情況下的結果，示範用原始位元組驗簽、先存原始內容再處理、用事件編號去重，以及換金鑰時怎麼補處理。C#、PHP 與 Node.js 程式都在沙盒實際執行過。
---

一家網路商店用第三方金流收款。客人付款成功後，金流商會 POST 一則付款通知（webhook）到商店的 `/webhooks/payment`，header 裡帶一個簽章 `X-Signature: sha256=…`。商店的程式驗過簽章，就自動把訂單從「待付款」改成「已付款」，倉庫隔天早上照「已付款」名單出貨。

這套流程跑了一年，客服每週都會接到幾通電話：「我已經轉帳了，訂單怎麼還是待付款？」客服到金流商後台一查，錢確實收到了，就手動把訂單改成已付款。大家以為是金流商偶爾漏送，直到有人把系統 log 裡的「簽章不符」拿出來數：一天 200 則付款通知，有 14 則驗簽失敗，其中 13 則是 ATM 轉帳。

以下的系統名稱、帳號、時間都是虛構的示範情境。文中的 C# 程式在 Ubuntu 24.04 沙盒以 .NET 8（SDK 8.0.134、ASP.NET Core runtime 8.0.34）實際執行，金流商和商店都跑在同一台沙盒裡，用 `HttpClient` 真的送出 HTTP 請求；PHP 程式用 PHP 8.3.6、Node.js 指令用 Node.js 22.24.0 實際執行。輸出與文中相同。

## 先把失敗的分組：失敗的幾乎都是 ATM

原本的接收程式長這樣。它的邏輯看起來很合理：框架把 JSON 轉成 `PaymentEvent` 物件，程式再把物件序列化成字串，用共用金鑰算 HMAC-SHA256，跟 header 裡的簽章比對：

```csharp
// 寫法 1：原本的寫法。先讓框架把 JSON 轉成物件，再序列化回字串算簽章
public static IResult V1(PaymentEvent evt, HttpRequest req)
{
    var sig = req.Headers["X-Signature"].ToString().Replace("sha256=", "");
    var body = JsonSerializer.Serialize(evt);
    var hash = HMACSHA256.HashData(Secret, Encoding.UTF8.GetBytes(body));
    if (Convert.ToHexString(hash).ToLowerInvariant() != sig)
    {
        Log.Reject("v1", evt.EventId, evt.Method, body);
        return Results.Unauthorized();
    }
    Orders.MarkPaid(evt);
    return Results.Ok();
}
```

`PaymentEvent` 的欄位順序、名稱都和金流商送來的一樣（用 `[JsonPropertyName("payer_name")]` 對應）。示範的金流商一天送出 200 則通知：187 則信用卡、持卡人姓名是英文；13 則 ATM 轉帳、付款人是中文姓名；另外有一位持卡人叫 `KEVIN O'NEIL`。全部送到寫法 1：

```figure caption="實際執行結果：200 筆付款通知有 14 筆驗簽失敗，ATM 轉帳 13 筆全部失敗，信用卡只失敗 1 筆" width="720"
<div style="font-family:var(--mono);font-size:13px;line-height:1.7;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere;">
<div style="color:#8FA3AD">$ ./webhook-demo day v1</div>
<div style="color:#fff;font-weight:700">== v1：送出 200 筆付款通知 ==</div>
<div>驗簽通過 186 筆，驗簽失敗（回 401）14 筆</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">&nbsp; ATM ：送出&nbsp; 13 筆，失敗 13 筆</div>
<div>&nbsp; CARD：送出 187 筆，失敗&nbsp; 1 筆</div>
<div>訂單仍是「待付款」：14 張</div>
<div>失敗的前幾筆：evt_0007、evt_0022、evt_0037 …</div>
</div>
```

如果失敗是隨機的（網路斷線、金流商偶發錯誤），應該平均分散在各種付款方式。ATM 13 筆全部失敗、信用卡 187 筆只失敗 1 筆，代表失敗跟內容有關。先分組再看個別的案子，是這類「偶爾失敗」問題最快的第一步。

## 把兩邊拿去算簽章的內容印出來

HMAC 的特性是：輸入差一個位元組，算出來的簽章就完全不同。所以不用猜，直接把「金流商簽章用的內容」和「我們拿去算的內容」並排印出來。寫法 1 在驗簽失敗時會把重新序列化的字串記進 log，拿第 7 筆（ATM 轉帳）來比：

```figure caption="實際執行結果：同一筆通知，金流商簽的是 181 bytes，寫法 1 算的是 190 bytes，差在付款人姓名被轉成 \uXXXX" width="1000"
<div style="font-family:var(--mono);font-size:12.5px;line-height:1.7;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere;">
<div style="color:#8FA3AD">$ ./webhook-demo diff</div>
<div style="color:#fff;font-weight:700">金流商簽章用的內容（181 bytes）：</div>
<div>{"event_id":"evt_0007","type":"payment.succeeded","order_no":"A10210007","amount":559,"currency":"TWD","method":"ATM",<span style="background:rgba(46,139,87,.45);color:#fff;padding:0 3px">"payer_name":"林志豪"</span>,"paid_at":"2026-10-21T09:21:00+08:00"}</div>
<div style="color:#fff;font-weight:700;margin-top:6px">v1 重新序列化後拿去算的內容（190 bytes）：</div>
<div>{"event_id":"evt_0007","type":"payment.succeeded","order_no":"A10210007","amount":559,"currency":"TWD","method":"ATM",<span style="background:rgba(176,58,46,.55);color:#fff;padding:0 3px">"payer_name":"\u6797\u5FD7\u8C6A"</span>,"paid_at":"2026-10-21T09:21:00+08:00"}</div>
<div style="color:#8FA3AD;margin-top:10px">$ ./webhook-demo diff2</div>
<div>v1，第 120 筆：</div>
<div>&nbsp; 收到："payer_name":"KEVIN O'NEIL"</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">&nbsp; 重算："payer_name":"KEVIN O\u0027NEIL"</div>
</div>
```

原因找到了：`System.Text.Json` 預設的編碼器會把非 ASCII 字元轉成 `\uXXXX`，也會跳脫 `'`、`<`、`>`、`&`、`+` 這些在 HTML 裡有特殊意義的字元（沙盒裡把 `林 ' < > & + " / é` 序列化，除了空白和 `/`，每個字元都被轉成 `\uXXXX`；改用 `UnsafeRelaxedJsonEscaping` 則只剩 `"` 被跳脫成 `\"`）。一個中文字在 UTF-8 是 3 bytes，變成 `\uXXXX` 是 6 bytes，三個字剛好多 9 bytes。轉成物件再轉回 JSON，對程式來說是「同樣的資料」，對 HMAC 來說是完全不同的輸入。

金流商那一側沒有跳脫，這在 .NET 以外的語言很常見。例如 Node.js 的 `JSON.stringify`，輸出和示範金流商送出的位元組一模一樣：

```text
$ node -e 'console.log(JSON.stringify({event_id:"evt_0007",type:"payment.succeeded",order_no:"A10210007",amount:559,currency:"TWD",method:"ATM",payer_name:"林志豪",paid_at:"2026-10-21T09:21:00+08:00"}))'
{"event_id":"evt_0007","type":"payment.succeeded","order_no":"A10210007","amount":559,"currency":"TWD","method":"ATM","payer_name":"林志豪","paid_at":"2026-10-21T09:21:00+08:00"}
```

PHP 的 `json_encode` 預設也會把中文轉成 `\uXXXX`（小寫十六進位），`/` 也會變成 `\/`（沙盒裡 `json_encode("林 / é")` 的結果是 `"\u6797 \/ \u00e9"`），所以 Laravel 裡寫成 `json_encode($request->all())` 再算簽章，一樣會踩到：

```php
<?php
$secret = 'whsec_demo_only_1234';
$raw = '{"event_id":"evt_0007","type":"payment.succeeded","order_no":"A10210007","amount":559,"currency":"TWD","method":"ATM","payer_name":"林志豪","paid_at":"2026-10-21T09:21:00+08:00"}';
$header = 'sha256=' . hash_hmac('sha256', $raw, $secret);

// 錯的：解析後再 json_encode 回去（Laravel 裡常見的 json_encode($request->all())）
$reencoded = json_encode(json_decode($raw, true));
echo "重新編碼：", $reencoded, "\n";
echo "重新編碼後驗簽：", hash_equals($header, 'sha256=' . hash_hmac('sha256', $reencoded, $secret)) ? '通過' : '失敗', "\n";

// 對的：用原始內容驗簽（Laravel 用 $request->getContent() 取得）
echo "原始內容驗簽：", hash_equals($header, 'sha256=' . hash_hmac('sha256', $raw, $secret)) ? '通過' : '失敗', "\n";
```

```text
$ php verify.php
重新編碼：{"event_id":"evt_0007","type":"payment.succeeded","order_no":"A10210007","amount":559,"currency":"TWD","method":"ATM","payer_name":"\u6797\u5fd7\u8c6a","paid_at":"2026-10-21T09:21:00+08:00"}
重新編碼後驗簽：失敗
原始內容驗簽：通過
```

（PHP 只用 CLI 執行了上面這段；Laravel 的 `$request->getContent()` 沒有在沙盒的 Laravel 專案裡實測。）

```mermaid caption="位元組在哪裡變了：金流商簽的是送出的原始位元組，寫法 1 算的是轉成物件再轉回來的新字串"
flowchart TD
    subgraph P["金流商"]
        A["組出 JSON<br/>payer_name: 林志豪"] --> B["對原始位元組<br/>算 HMAC-SHA256"]
    end
    B -- "body（181 bytes）＋ X-Signature" --> C
    subgraph S["商店：寫法 1"]
        C["框架把 body<br/>轉成 PaymentEvent"] --> D["JsonSerializer.Serialize<br/>林志豪 → \u6797…"]
        D --> E["對新字串（190 bytes）<br/>算 HMAC-SHA256"]
        E --> F{"簽章相同？"}
        F -- 否 --> G["回 401<br/>訂單停在待付款"]
    end
    style D fill:#F6D5CF,stroke:#B03A2E
    style G fill:#F6D5CF,stroke:#B03A2E
```

## 換掉編碼器，只是把問題延後

網路上針對「中文被轉成 \uXXXX」最常見的建議，是序列化時改用 `UnsafeRelaxedJsonEscaping` 這個編碼器：

```csharp
// 寫法 2：網路上常見的「修法」：序列化時不要跳脫中文
static readonly JsonSerializerOptions Relaxed =
    new() { Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping };

var body = JsonSerializer.Serialize(evt, Relaxed);   // 其餘和寫法 1 相同
```

換上去之後，那一天的 200 筆全部通過，看起來修好了。但驗簽還是建立在「重新序列化出來的字串，剛好和金流商送的一模一樣」這個前提上。欄位順序、空白、數字寫法、欄位多寡，任何一項不同都會失敗。示範其中一種：金流商某天在通知裡加了一個新欄位 `installments`（分期期數），`PaymentEvent` 沒有這個屬性，轉成物件時被丟掉，重算的字串就少了一段（`diff2` 同一次執行的後半段輸出）：

```text
v2，金流商新增欄位：
  收到：{"event_id":"evt_0004","type":"payment.succeeded","order_no":"A10210004","amount":448,"currency":"TWD","method":"CARD","payer_name":"CHANG WEI","installments":0,"paid_at":"2026-10-21T14:05:00+08:00"}
  重算：{"event_id":"evt_0004","type":"payment.succeeded","order_no":"A10210004","amount":448,"currency":"TWD","method":"CARD","payer_name":"CHANG WEI","paid_at":"2026-10-21T14:05:00+08:00"}
```

這次不是 7% 的通知失敗，是新欄位上線那一刻起 100% 失敗。很多 API 把新增欄位視為相容的變更，不一定會事先通知。欄位順序、空白與數字寫法這三種情況本文沒有逐一執行，道理相同：只要重算的位元組跟收到的不同，簽章就對不上。

## 正確做法：先用原始位元組驗簽，驗過了才轉成物件

簽章保護的是「金流商送出的那串位元組」，所以驗簽也要用收到的那串位元組，不經過任何解析。驗過之後，再從同一串位元組轉成物件：

```csharp
// 寫法 3：用收到的原始位元組驗簽，驗過了才轉成物件
public static async Task<IResult> V3(HttpRequest req)
{
    if (req.ContentLength is > 64 * 1024) return Results.StatusCode(413);
    using var ms = new MemoryStream();
    await req.Body.CopyToAsync(ms);
    byte[] raw = ms.ToArray();

    if (!Signature.Verify(raw, req.Headers["X-Signature"].ToString(), Secret))
    {
        Log.Reject("v3", "?", "?", Encoding.UTF8.GetString(raw));
        return Results.Unauthorized();
    }
    var evt = JsonSerializer.Deserialize<PaymentEvent>(raw)!;
    Orders.MarkPaid(evt);
    return Results.Ok();
}

public static class Signature
{
    // header 格式：sha256=<64 個十六進位字元>
    public static bool Verify(byte[] raw, string header, params byte[][] secrets)
    {
        if (!header.StartsWith("sha256=", StringComparison.Ordinal)) return false;
        byte[] expected;
        try { expected = Convert.FromHexString(header.AsSpan(7)); }   // 大小寫都接受
        catch (FormatException) { return false; }

        foreach (var secret in secrets)
        {
            var actual = HMACSHA256.HashData(secret, raw);
            if (CryptographicOperations.FixedTimeEquals(actual, expected)) return true;
        }
        return false;
    }
}
```

和寫法 1 相比，除了改用原始位元組，還順手改了三個地方：

- **比對前先把十六進位轉成位元組。** 寫法 1 用 `ToLowerInvariant()` 後比字串，金流商哪天改送大寫十六進位就全部失敗；`Convert.FromHexString` 大小寫都接受。
- **用固定時間比對（`FixedTimeEquals`）。** 一般的 `==` 遇到第一個不同的字元就停，回應時間會透露「前面幾個字元對了」。固定時間比對不管哪裡不同，花的時間都一樣。
- **`secrets` 可以放不只一把金鑰。** 換金鑰時，新、舊兩把同時接受一段時間，下面會用到。

這個示範的接收端是 ASP.NET Core minimal API，handler 參數裡沒有綁定 body 的物件，所以可以直接讀 `Request.Body`。用 MVC controller 且 action 參數已經有 `[FromBody]` 時，body 會先被框架讀掉，要改成不綁定 body 的 action 自己讀，或在 model binding 之前（例如 middleware 裡）呼叫 `Request.EnableBuffering()`，讀完把 `Position` 設回 0；這兩種寫法本文沒有實際執行。

三種寫法在六種情況下的結果：

```figure caption="實際執行結果：三種寫法都擋得下被竄改和簽錯的通知；合法的通知只有寫法 3 四種都收得下" width="720"
<div style="font-family:var(--sans);font-size:14px;color:#1B2B3A;">
<table style="border-collapse:collapse;width:100%;text-align:center;">
<tr><th style="padding:9px 10px;text-align:left;background:#1B2B3A;color:#fff;">情況</th><th style="padding:9px 6px;background:#1B2B3A;color:#fff;">寫法 1<br/><span style="font-weight:400;font-size:12px;color:#C9D6DB">重新序列化</span></th><th style="padding:9px 6px;background:#1B2B3A;color:#fff;">寫法 2<br/><span style="font-weight:400;font-size:12px;color:#C9D6DB">換編碼器</span></th><th style="padding:9px 6px;background:#1B2B3A;color:#fff;">寫法 3<br/><span style="font-weight:400;font-size:12px;color:#C9D6DB">原始位元組</span></th></tr>
<tr><td colspan="4" style="padding:6px 10px;text-align:left;background:#EEF2F3;font-size:12.5px;color:#55656E;">合法的通知（應該通過）</td></tr>
<tr><td style="padding:8px 10px;text-align:left;border-bottom:1px solid #DDE3E6;">信用卡，英文姓名</td><td style="background:#DCEAE7;border-bottom:1px solid #fff;">通過</td><td style="background:#DCEAE7;border-bottom:1px solid #fff;">通過</td><td style="background:#DCEAE7;border-bottom:1px solid #fff;">通過</td></tr>
<tr><td style="padding:8px 10px;text-align:left;border-bottom:1px solid #DDE3E6;">ATM，中文姓名</td><td style="background:#F6D5CF;color:#8E2A20;font-weight:700;border-bottom:1px solid #fff;">擋下</td><td style="background:#DCEAE7;border-bottom:1px solid #fff;">通過</td><td style="background:#DCEAE7;border-bottom:1px solid #fff;">通過</td></tr>
<tr><td style="padding:8px 10px;text-align:left;border-bottom:1px solid #DDE3E6;">姓名有撇號</td><td style="background:#F6D5CF;color:#8E2A20;font-weight:700;border-bottom:1px solid #fff;">擋下</td><td style="background:#DCEAE7;border-bottom:1px solid #fff;">通過</td><td style="background:#DCEAE7;border-bottom:1px solid #fff;">通過</td></tr>
<tr><td style="padding:8px 10px;text-align:left;border-bottom:1px solid #DDE3E6;">金流商新增欄位</td><td style="background:#F6D5CF;color:#8E2A20;font-weight:700;border-bottom:1px solid #fff;">擋下</td><td style="background:#F6D5CF;color:#8E2A20;font-weight:700;border-bottom:1px solid #fff;">擋下</td><td style="background:#DCEAE7;border-bottom:1px solid #fff;">通過</td></tr>
<tr><td colspan="4" style="padding:6px 10px;text-align:left;background:#EEF2F3;font-size:12.5px;color:#55656E;">不該收的通知（應該擋下）</td></tr>
<tr><td style="padding:8px 10px;text-align:left;border-bottom:1px solid #DDE3E6;">金額 485 被改成 1 元</td><td style="background:#DCEAE7;border-bottom:1px solid #fff;">擋下</td><td style="background:#DCEAE7;border-bottom:1px solid #fff;">擋下</td><td style="background:#DCEAE7;border-bottom:1px solid #fff;">擋下</td></tr>
<tr><td style="padding:8px 10px;text-align:left;">用錯的金鑰簽章</td><td style="background:#DCEAE7;">擋下</td><td style="background:#DCEAE7;">擋下</td><td style="background:#DCEAE7;">擋下</td></tr>
</table>
<div style="font-family:var(--mono);font-size:12px;color:#55656E;margin-top:8px;text-align:left;">$ ./webhook-demo matrix ／ 綠色：結果正確；紅色：合法的通知被擋下</div>
</div>
```

寫法 1 和寫法 2 都擋得下竄改，所以在測試環境用「改一個字看會不會被擋」來驗收，三種寫法都會過關。要測的是另一半：內容有中文、有符號、多了欄位的合法通知收不收得下。

寫法 3 接收同一天的 200 筆：

```text
$ ./webhook-demo day v3
== v3：送出 200 筆付款通知 ==
驗簽通過 200 筆，驗簽失敗（回 401）0 筆
  ATM ：送出  13 筆，失敗  0 筆
  CARD：送出 187 筆，失敗  0 筆
訂單仍是「待付款」：0 張
```

要找自己的系統有沒有同樣的寫法，可以搜尋算 HMAC 的地方，看它前面一兩行拿去算的是什麼。示範專案的結果如下：`Provider.cs` 是模擬的金流商；`Receivers.cs` 第 16、34 行是寫法 1、2，拿去算的是 `Serialize` 出來的字串；第 75 行是寫法 3，拿去算的是 `raw`：

```text
$ grep -rn -B1 "HMACSHA256.HashData" --include=*.cs .
./Provider.cs-46-    public static string Sign(byte[] body, byte[]? secret = null) =>
./Provider.cs:47:        "sha256=" + Convert.ToHexString(HMACSHA256.HashData(secret ?? Secret, body)).ToLowerInvariant();
--
./Receivers.cs-15-        var body = JsonSerializer.Serialize(evt);
./Receivers.cs:16:        var hash = HMACSHA256.HashData(Secret, Encoding.UTF8.GetBytes(body));
--
./Receivers.cs-33-        var body = JsonSerializer.Serialize(evt, Relaxed);
./Receivers.cs:34:        var hash = HMACSHA256.HashData(Secret, Encoding.UTF8.GetBytes(body));
--
./Receivers.cs-74-        {
./Receivers.cs:75:            var actual = HMACSHA256.HashData(secret, raw);
```

PHP 專案可以改搜尋 `hash_hmac`，看第二個參數是不是 `$request->getContent()` 或 `file_get_contents('php://input')`。

也要回頭看金流商文件，確認它簽的到底是什麼。本文示範的是「對整個 body 算 HMAC-SHA256」，GitHub 的 webhook 也是這種做法（依 GitHub 官方文件：header 是 `X-Hub-Signature-256`，內容是 `sha256=` 加上對 payload 算的 HMAC 十六進位字串，並建議用固定時間比對）。有些服務會把時間戳一起放進簽章內容，用來擋重送的舊請求；有些表單格式的通知，則是把欄位照規定排序、組成字串再算。那種情況要完全照文件的組法，不能自己重新組。

## 卡住的訂單怎麼補：先存原始內容，再驗簽、再處理

修好驗簽之後，還有兩件事：已經卡住的訂單，以及下次驗簽又因為別的原因失敗時，怎麼補得回來。

卡住的 14 張，舊程式只在 log 留了 `event_id` 和重算後的字串，原始內容沒有留。簽章對不上時，重算後的字串也沒辦法拿來補。能做的只有到金流商後台逐筆確認付款狀態，或用後台的重送功能、查詢 API 再要一次（各家金流商提供的功能不同，本文沒有實際操作任何金流商後台）。客服之前手動改過的訂單，也要一起對一次，確認金額和付款紀錄相符。

之後的做法是：收到通知時，不管簽章對不對，先把原始位元組和 header 存進一張收件匣表，再驗簽，驗過才處理；處理時用 `event_id` 去重，金流商重送同一則通知也只會處理一次：

```csharp
// 收件匣：不論驗簽結果，先把原始內容和 header 存下來
public static async Task<IResult> Receive(HttpRequest req)
{
    if (req.ContentLength is > 64 * 1024) return Results.StatusCode(413);
    using var ms = new MemoryStream();
    await req.Body.CopyToAsync(ms);
    var entry = new InboxEntry
    {
        Raw = ms.ToArray(),
        SignatureHeader = req.Headers["X-Signature"].ToString(),
        ReceivedAt = DateTime.Now,
    };
    lock (Entries) { entry.Id = Entries.Count + 1; Entries.Add(entry); }   // 1. 先存

    if (!Signature.Verify(entry.Raw, entry.SignatureHeader, Secrets))      // 2. 再驗
    {
        entry.Status = "驗簽失敗";
        return Results.Unauthorized();
    }
    Process(entry);                                                        // 3. 驗過才處理
    return Results.Ok();
}

// 修正設定後：把驗簽失敗的那幾筆用現在的金鑰重新驗一次
public static (int Checked, int Processed, int StillFailed) Replay()
{
    int chk = 0, ok = 0, bad = 0;
    foreach (var e in Entries.Where(e => e.Status == "驗簽失敗").ToList())
    {
        chk++;
        if (Signature.Verify(e.Raw, e.SignatureHeader, Secrets)) { Process(e); ok++; }
        else bad++;
    }
    return (chk, ok, bad);
}
```

示範用記憶體裡的 `List` 代替資料表，`Orders.MarkPaid` 用一個 `HashSet` 記已處理的 `event_id`。正式系統要存進資料庫，`event_id` 設唯一索引，做法和[〈按一次結帳卻成立兩張訂單〉](https://hn83320589.github.io/wenda-studio/blog/idempotency-key-double-submit/)那篇的冪等鍵相同。收件匣裡的驗簽失敗紀錄只用來重新驗證，不能跳過驗簽直接處理；存下來的內容含有付款人姓名，保存期限與存取權限要和訂單資料一樣管理。

用一個常見的情況試一次：金流商後台換了簽章金鑰，商店的設定晚了一段時間才換。12 則通知裡，前 4 則用舊金鑰、後 8 則用新金鑰：

```figure caption="實際執行結果：換金鑰期間 8 筆驗簽失敗，原始內容都在收件匣；設定改成新、舊金鑰都接受後重新驗證，8 筆補處理完成，金流商重送的那一則被 event_id 擋下" width="860"
<div style="font-family:var(--mono);font-size:13px;line-height:1.7;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere;">
<div style="color:#8FA3AD">$ ./webhook-demo rotate</div>
<div style="color:#fff;font-weight:700">== 金流商換金鑰後、商店設定還沒換 ==</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">收件匣 12 筆：已處理 4 筆、驗簽失敗 8 筆；已付款訂單 4 張</div>
<div style="background:rgba(46,139,87,.32);border-left:3px solid #5FBF8A;margin:0 -12px;padding:0 9px;color:#fff">-- 設定改成新、舊金鑰都接受，重新驗證驗簽失敗的 8 筆：通過 8 筆，仍失敗 0 筆</div>
<div>-- 金流商重送 evt_0008，再跑一次補處理：要重新驗證 0 筆</div>
<div style="color:#fff;font-weight:700">== 最後 ==</div>
<div style="background:rgba(46,139,87,.32);border-left:3px solid #5FBF8A;margin:0 -12px;padding:0 9px;color:#fff">收件匣 13 筆：已處理 12 筆、重複（略過） 1 筆；已付款訂單 12 張</div>
</div>
```

如果一開始就有收件匣，這次 ATM 訂單的事故也一樣：改完驗簽程式，把收件匣裡驗簽失敗的那幾筆重新驗一次，就能補處理，不用一張一張到金流商後台查。

另外兩件小事也值得一起補上：

- **驗簽失敗的比例要有人看。** 一天 14 則「簽章不符」在 log 裡躺了一年，是因為沒有人每天看這個數字。收件匣有狀態欄，每天算一次驗簽失敗的筆數，超過 0 就通知，比等客人打電話早得多。
- **每天用另一條路對一次帳。** 驗簽修好了，也可能有通知根本沒送到。每天把「建立超過一段時間、仍是待付款」的訂單列出來，跟金流商的交易紀錄（後台匯出或查詢 API）比對一次。

## 排查流程

下次遇到「付款通知偶爾驗簽失敗」，可以照這個順序查：

```mermaid caption="付款通知偶爾驗簽失敗時的排查順序"
flowchart TD
    A["付款通知偶爾<br/>驗簽失敗"] --> B["把失敗的通知分組：<br/>付款方式、時間<br/>金額、欄位內容"]
    B --> C{"集中在某一類內容？"}
    C -- 是 --> D["印出兩邊拿去算簽章的內容<br/>比對位元組與長度"]
    D --> E{"程式是解析後<br/>再序列化？"}
    E -- 是 --> F["改用收到的原始位元組驗簽<br/>驗過才轉成物件"]
    E -- 否 --> G["對照金流商文件：<br/>簽的是哪些內容、怎麼組"]
    C -- 否 --> H{"從某個時間點起<br/>全部失敗？"}
    H -- 是 --> I["查那天改了什麼：<br/>換金鑰、新增欄位<br/>換框架版本"]
    H -- 否 --> G
    F --> J["補救：金流商後台確認<br/>或重送卡住的訂單"]
    G --> J
    I --> J
    J --> K["之後：先存原始內容<br/>event_id 去重<br/>每天看失敗筆數"]
    style D fill:#F6D5CF,stroke:#B03A2E
    style F fill:#DCEAE7,stroke:#2F7F78
    style K fill:#DCEAE7,stroke:#2F7F78
```

## 結論

- **「偶爾失敗」先分組。** 失敗集中在 ATM 轉帳，代表問題在內容，不是網路。
- **簽章保護的是位元組，不是資料。** 轉成物件再轉回 JSON，對程式來說是同樣的資料，對 HMAC 是不同的輸入；.NET 的 `System.Text.Json` 和 PHP 的 `json_encode` 預設都會把中文轉成 `\uXXXX`。
- **換編碼器只是把問題延後。** 欄位順序、空白、數字寫法、新欄位，任何一項不同都會讓重算的字串對不上。
- **用收到的原始位元組驗簽，驗過了才轉成物件。** 比對前把十六進位轉成位元組，用固定時間比對；換金鑰期間新、舊兩把都接受。
- **先存原始內容，再驗簽、再處理。** 驗簽邏輯或金鑰設定出錯時，改完重新驗證就能補回來；用 `event_id` 去重，金流商重送也不會重複入帳。
- **驗收要測合法的通知收不收得下。** 只測「竄改會被擋」，三種寫法都會過關。

如果你的系統也有「大部分正常、偶爾幾筆對不上」的串接，問達工作室可以先把失敗的紀錄分組、找出共同點，再把驗證、收件匣和每日對帳一起補上。

> 本文的 `webhook-demo`（三種接收寫法、收件匣與模擬金流商）在 Ubuntu 24.04 沙盒以 .NET SDK 8.0.134、ASP.NET Core runtime 8.0.34 實際執行，`verify.php` 與 `json_encode` 用 PHP 8.3.6 CLI、`JSON.stringify` 用 Node.js 22.24.0 實際執行，兩種編碼器的跳脫結果也用同一版 .NET 另寫一支小程式實際執行，文中的輸出與實際輸出相同；金流商是同一支程式裡模擬的，付款資料與姓名都是虛構的。MVC controller 搭配 `[FromBody]` 或 `Request.EnableBuffering()` 的寫法、Laravel 的 `$request->getContent()`、欄位順序／空白／數字寫法不同的三種情況、金流商後台的重送與查詢功能都沒有實際執行；GitHub webhook 的簽章格式是依 GitHub 官方文件整理，沒有實測。
