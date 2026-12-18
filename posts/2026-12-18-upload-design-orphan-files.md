---
title: 上傳資料夾 12.3 GB，商品真正用到的只有 4 GB，還有 9 個商品共用一張「新圖.jpg」：上傳功能怎麼設計才不會越長越大
date: 2026-12-18
category: 開發實作
summary: 後台上傳商品圖，檔案用原檔名存進網站目錄、選圖就先上傳、換圖和刪商品都不處理舊檔，三年下來資料夾 12.3 GB，有 2,557 個檔案沒有任何商品在用，37 組商品因為同名覆蓋而共用同一張圖。這篇用一個示範情境，先盤點檔案和資料表對不對得上，再把上傳改成前後端都限制大小與類型、檔名由系統產生、存在網站目錄外、用狀態欄記錄每個檔案的去向，並示範每晚把沒人用的檔案移到隔離區、30 天後才刪。文中 C# 與 SQL 都在 .NET 8 與 MariaDB 實際執行過。
---

主機的空間檢查在半夜發出告警：使用率超過 85%。`du` 一看，這次佔最多的是網站底下的 `wwwroot/uploads`，裡面全是後台上傳的商品圖，12 GB 多。

同一週，負責上架的同事也回報一件怪事：「商品 239 的圖變成另一個商品的，我重新上傳一次，換成商品 202 的圖不見了。」

這兩件事是同一個上傳功能造成的。這篇先示範怎麼把資料夾裡的檔案和資料表對一次，看清楚哪些檔案有人在用、哪些沒有，再把上傳改成四個設計決定：前後端都限制大小與類型、檔名由系統產生、上傳後先記成「待確認」、清理時先隔離再刪除。

以下的商店、商品編號、檔名與時間都是虛構的示範情境。檔案與資料是用腳本模擬舊寫法三年的操作產生的（檔案只有開頭幾個 byte 是真的圖片格式，其餘是空白，大小是檔案長度）。文中的 C# 與 SQL 都在 Ubuntu 24.04、.NET 8.0.134 SDK、MariaDB 10.11.14 實際執行過，輸出與文中相同。

## 先盤點：資料夾裡的檔案，和資料表指著的檔案對一次

只看資料夾大小，不知道能不能刪。第一步是把「資料表說它在用的檔案」匯出來：

```bash
mysql shop -N -B -e "SELECT id, image_path FROM products" > refs.tsv
```

再用一支小程式掃過 `uploads`，和這份清單比對。核心是這幾行（節錄）：

```csharp
var used = refs.Select(r => r.Name).Where(files.ContainsKey).ToHashSet();
var unused = files.Values.Where(f => !used.Contains(f.Name)).ToList();
var shared = refs.GroupBy(r => r.Name).Where(g => g.Count() > 1).ToList();
var missing = refs.Where(r => !files.ContainsKey(r.Name)).ToList();
var kinds = files.Values.GroupBy(f => FileSniffer.Detect(f.FullName))
    .Where(g => !Allowed.Contains(g.Key)).ToList();
```

`FileSniffer.Detect` 看的是檔案開頭幾個 byte，不看副檔名，後面上傳檢查也用同一支（程式碼在後面）。跑出來是這樣：

```figure caption="實際執行結果：3,793 個檔案裡，有 2,557 個沒有任何商品在用" width="720"
<div style="font-family:var(--mono);font-size:14px;line-height:1.8;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD">$ dotnet run -- audit wwwroot/uploads refs.tsv</div>
<div style="display:grid;grid-template-columns:11em 5em auto;"><span>uploads 檔案</span><span style="text-align:right">3,793 個</span><span>&nbsp;&nbsp;12.3 GB</span></div>
<div style="display:grid;grid-template-columns:11em 5em auto;"><span>被商品引用</span><span style="text-align:right">1,236 個</span><span>&nbsp;&nbsp;4.0 GB</span></div>
<div style="display:grid;grid-template-columns:11em 5em auto;background:rgba(176,58,46,.28);border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;color:#fff;"><span>沒有被引用</span><span style="text-align:right">2,557 個</span><span>&nbsp;&nbsp;8.3 GB</span></div>
<div style="display:grid;grid-template-columns:11em 5em auto;"><span>&nbsp;&nbsp;其中超過 90 天</span><span style="text-align:right">2,191 個</span><span>&nbsp;&nbsp;7.1 GB</span></div>
<div style="background:rgba(176,58,46,.28);border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;color:#fff;">多個商品共用一個檔&nbsp;&nbsp;37 組，牽涉 97 個商品</div>
<div>&nbsp;&nbsp;新圖.jpg：9 個商品（202, 239, 397, 712…）</div>
<div>&nbsp;&nbsp;image.jpg：8 個商品（433, 524, 605, 758…）</div>
<div>&nbsp;&nbsp;下載.jpg：5 個商品（347, 1022, 1056, 1116…）</div>
<div style="border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;">資料表指向的檔案不見&nbsp;&nbsp;16 筆</div>
<div>內容不是 JPG/PNG/WebP：</div>
<div style="border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;">&nbsp;&nbsp;heic&nbsp;&nbsp;345 個&nbsp;&nbsp;被引用 112 個&nbsp;&nbsp;例：IMG_2980.HEIC</div>
<div>&nbsp;&nbsp;mov&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;1 個&nbsp;&nbsp;被引用 0 個&nbsp;&nbsp;&nbsp;例：IMG_2231.MOV</div>
<div style="border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;">&nbsp;&nbsp;php&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;1 個&nbsp;&nbsp;被引用 0 個&nbsp;&nbsp;&nbsp;例：test.php</div>
<div>副檔名 .jpg、內容是 PNG&nbsp;&nbsp;3 個</div>
</div>
```

每一行都對應一個問題：

- **沒有被引用 2,557 個、8.3 GB。** 三分之二的空間是沒有任何商品在用的檔案。
- **37 組商品共用同一個檔。** 「商品 239 的圖變成別人的」就是這個：兩個商品上傳了同名的 `新圖.jpg`，後上傳的蓋掉先上傳的。手機照片的 `IMG_xxxx.jpg` 流水號在不同手機之間也會重複，一樣會互蓋。
- **16 筆指向的檔案不見了。** 示範情境裡，之前有人為了騰空間，手動刪掉一批大於 8 MB 的檔案，其中 16 個其實還有商品在用。只看檔案大小就刪，就會這樣。
- **345 個 HEIC，112 個正被商品使用。** iPhone 預設的照片格式，不是每個瀏覽器都能顯示。
- **一個 `test.php` 放在網站目錄裡。** 如果主機會執行 PHP，這個檔案用網址就能打開執行。

## 舊的上傳程式做了什麼

示範情境裡的舊程式大致是這樣（示意，沒有實際執行；資料是用同樣的邏輯模擬出來的）：

```csharp
// 舊寫法（示意）：後台選了圖就呼叫這支，表單還沒按儲存
[HttpPost("api/upload")]
public async Task<IActionResult> Upload(IFormFile file)
{
    var path = Path.Combine(_env.WebRootPath, "uploads", file.FileName);  // 用使用者給的檔名
    using var fs = new FileStream(path, FileMode.Create);                   // 同名就直接覆蓋
    await file.CopyToAsync(fs);                                             // 沒有檢查大小與內容
    return Ok(new { url = "/uploads/" + file.FileName });
}
```

加上兩個「沒做的事」：換圖時只改 `products.image_path`，舊檔不動；刪商品時只刪資料列，檔案不動。孤兒檔就從這幾條路累積起來：

```mermaid caption="舊寫法：檔案寫進 uploads 之後，沒有任何地方記得它還有沒有人用"
flowchart TB
    A["後台選了一張圖"] --> B["立刻上傳<br/>存成 uploads/原檔名"]
    B --> C{"同名檔案<br/>已經存在？"}
    C -->|是| D["直接覆蓋<br/>其他商品的圖跟著變"]
    C -->|否| E["新檔案"]
    D --> F{"按下儲存？"}
    E --> F
    F -->|"換一張、離開頁面"| G["檔案留著<br/>沒有商品指著它"]
    F -->|是| H["products.image_path<br/>指向這個檔"]
    H --> I["之後換圖<br/>或刪除商品"]
    I --> G
```

微軟的 ASP.NET Core 上傳文件也寫明：不要用使用者提供的檔名存檔，要由程式產生安全的檔名。下面四個設計決定，就是把上面每一條路堵起來。

## 決定一：大小與類型，前後端都要擋

前端的檢查只是讓使用者早點知道，省得等 9 MB 傳完才被拒絕：

```html
<input type="file" name="file" accept="image/jpeg,image/png,image/webp">
<script>
  // 只是提早提醒，真正的檢查在後端
  document.querySelector('input[name=file]').addEventListener('change', e => {
    const f = e.target.files[0];
    if (f && f.size > 5 * 1024 * 1024) {
      alert(`這張圖 ${(f.size / 1024 / 1024).toFixed(1)} MB，請小於 5 MB`);
      e.target.value = '';
    }
  });
</script>
```

用 Playwright 選一張 5.6 MB 的圖，跳出「這張圖 5.6 MB，請小於 5 MB」，欄位被清空。但 `accept` 和這段 JavaScript 都可以被繞過，直接對 API 送請求就不會經過它們，所以後端一定要再檢查一次：

```csharp
public record UploadCheck(bool Ok, string? Error, string? Ext, string? ContentType);

public static class UploadRules
{
    public const long MaxBytes = 5 * 1024 * 1024;           // 檔案本身上限 5 MB
    public const long MaxRequestBytes = 6 * 1024 * 1024;    // 整個請求上限，留空間給 multipart 表頭

    static readonly Dictionary<string, (string Ext, string ContentType)> Allowed = new()
    {
        ["jpeg"] = (".jpg", "image/jpeg"),
        ["png"]  = (".png", "image/png"),
        ["webp"] = (".webp", "image/webp"),
    };

    public static UploadCheck Check(long length, ReadOnlySpan<byte> header)
    {
        if (length == 0) return new(false, "檔案是空的", null, null);
        if (length > MaxBytes) return new(false, $"檔案 {length / 1024.0 / 1024:F1} MB，超過 5 MB", null, null);
        var kind = FileSniffer.Detect(header);                  // 看內容，不看檔名和瀏覽器送來的 Content-Type
        if (!Allowed.TryGetValue(kind, out var t))
            return new(false, $"只接受 JPG、PNG、WebP（這個檔案是 {kind}）", null, null);
        return new(true, null, t.Ext, t.ContentType);           // 存檔的副檔名由內容決定
    }

    // 原始檔名只留來顯示：去掉路徑、控制字元，限制長度
    public static string DisplayName(string? raw)
    {
        var name = Path.GetFileName((raw ?? "").Replace('\\', '/'));
        name = new string(name.Where(c => !char.IsControl(c)).ToArray()).Trim();
        return name.Length == 0 ? "未命名" : name[..Math.Min(name.Length, 100)];
    }
}
```

判斷內容的 `FileSniffer`，盤點和上傳用的是同一支：

```csharp
// 看檔案開頭幾個 byte 判斷實際內容，不看副檔名
public static string Detect(ReadOnlySpan<byte> h)
{
    if (h.Length >= 3 && h[0] == 0xFF && h[1] == 0xD8 && h[2] == 0xFF) return "jpeg";
    if (h.Length >= 8 && h[..8].SequenceEqual(new byte[] { 0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A })) return "png";
    if (h.Length >= 12 && h[..4].SequenceEqual("RIFF"u8) && h[8..12].SequenceEqual("WEBP"u8)) return "webp";
    if (h.Length >= 12 && h[4..8].SequenceEqual("ftyp"u8))          // HEIC、MOV、MP4 都是 ftyp 開頭，再看後面的品牌
        return h[8..12].SequenceEqual("heic"u8) ? "heic" : h[8..12].SequenceEqual("qt  "u8) ? "mov" : "ftyp";
    if (h.Length >= 5 && h[..5].SequenceEqual("<?php"u8)) return "php";
    return "unknown";
}
```

JPEG 只比前 3 個 byte（`FF D8 FF`）。微軟文件的範例列的是 `FF D8 FF E0`、`E2`、`E3`，但手機照片常見的是帶 EXIF 的 `FF D8 FF E1`，照抄範例會把一般手機照片擋掉。

API 端點用 ASP.NET Core 的 minimal API，`RequestSizeLimit` 讓超過 6 MB 的請求在讀完之前就被拒絕：

```csharp
// 存放位置在網站根目錄（wwwroot）之外，不能直接用網址打開
var storageRoot = builder.Configuration["StorageRoot"] ?? "/var/app-data/uploads";

app.MapPost("/api/uploads", async (HttpRequest req) =>
{
    var form = await req.ReadFormAsync();
    var file = form.Files["file"];
    if (file is null) return Results.BadRequest(new { error = "沒有收到檔案" });

    var header = new byte[16];
    await using (var s = file.OpenReadStream()) { _ = await s.ReadAtLeastAsync(header, header.Length, throwOnEndOfStream: false); }
    var check = UploadRules.Check(file.Length, header);
    if (!check.Ok) return Results.BadRequest(new { error = check.Error });

    // 檔名由系統產生：年/月/隨機值；原始檔名只存進資料表
    var key = $"{DateTime.Now:yyyy/MM}/{Guid.NewGuid():N}{check.Ext}";
    var path = Path.Combine(storageRoot, key);
    Directory.CreateDirectory(Path.GetDirectoryName(path)!);
    string sha256;
    await using (var src = file.OpenReadStream())
    await using (var dst = new FileStream(path, FileMode.CreateNew))   // 已存在就丟例外，絕不覆蓋
    {
        await src.CopyToAsync(dst);
        dst.Position = 0;
        sha256 = Convert.ToHexString(await SHA256.HashDataAsync(dst)).ToLowerInvariant();
    }
    // 接著寫一筆 uploaded_files，status = 'pending'（示範 API 沒有連資料庫，直接回傳這些欄位）
    return Results.Created($"/files/{key}", new
    {
        storage_key = key,
        original_name = UploadRules.DisplayName(file.FileName),
        content_type = check.ContentType,
        size_bytes = file.Length,
        sha256,
        status = "pending"
    });
}).WithMetadata(new RequestSizeLimitAttribute(UploadRules.MaxRequestBytes));
```

用 curl 送 9 個檔案進去：

```figure caption="實際執行結果：用 curl 對上傳 API 送出 9 個檔案" width="720"
<div style="font-family:var(--sans);font-size:15px;color:#1B2B3A;background:#F7F5F0;border-radius:10px;padding:20px 22px">
<table style="width:100%;margin:0;border-collapse:collapse;font-family:var(--sans);line-height:1.45">
<thead><tr style="text-align:left;border-bottom:2px solid #1B2B3A">
<th style="padding:8px 6px">送出的檔案</th><th style="padding:8px 6px">狀態</th><th style="padding:8px 6px">結果</th></tr></thead>
<tbody>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(47,127,120,.12)"><td style="padding:8px 6px">IMG_3105.jpg（3.2 MB）</td><td style="padding:8px 6px;color:#2F7F78;font-weight:700">201</td><td style="padding:8px 6px">存成 <code>2026/12/05b5…e0.jpg</code></td></tr>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(47,127,120,.12)"><td style="padding:8px 6px">截圖.jpg（內容是 PNG）</td><td style="padding:8px 6px;color:#2F7F78;font-weight:700">201</td><td style="padding:8px 6px">存成 <code>…bc7.png</code>，副檔名照內容</td></tr>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(47,127,120,.12)"><td style="padding:8px 6px">banner.webp</td><td style="padding:8px 6px;color:#2F7F78;font-weight:700">201</td><td style="padding:8px 6px">存成 <code>…977.webp</code></td></tr>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(47,127,120,.12)"><td style="padding:8px 6px">../../appsettings.json<br/><span style="font-size:13px;color:#5B6B73">（內容是 JPEG）</span></td><td style="padding:8px 6px;color:#2F7F78;font-weight:700">201</td><td style="padding:8px 6px">存成 <code>…2c1.jpg</code>，檔名只記 appsettings.json</td></tr>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(176,58,46,.08)"><td style="padding:8px 6px">IMG_3108.jpg（5.6 MB）</td><td style="padding:8px 6px;color:#B03A2E;font-weight:700">400</td><td style="padding:8px 6px">檔案 5.6 MB，超過 5 MB</td></tr>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(176,58,46,.08)"><td style="padding:8px 6px">IMG_3110.jpg（9.1 MB）</td><td style="padding:8px 6px;color:#B03A2E;font-weight:700">413</td><td style="padding:8px 6px">請求超過 6 MB，沒讀完就拒絕</td></tr>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(176,58,46,.08)"><td style="padding:8px 6px">IMG_3112.HEIC</td><td style="padding:8px 6px;color:#B03A2E;font-weight:700">400</td><td style="padding:8px 6px">只接受 JPG、PNG、WebP（heic）</td></tr>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(176,58,46,.08)"><td style="padding:8px 6px">banner.jpg（內容是 PHP）</td><td style="padding:8px 6px;color:#B03A2E;font-weight:700">400</td><td style="padding:8px 6px">只接受 JPG、PNG、WebP（php）</td></tr>
<tr style="background:rgba(176,58,46,.08)"><td style="padding:8px 6px">empty.jpg（0 byte）</td><td style="padding:8px 6px;color:#B03A2E;font-weight:700">400</td><td style="padding:8px 6px">檔案是空的</td></tr>
</tbody></table>
<div style="margin-top:12px;font-size:13px;color:#5B6B73">存檔名稱中間的隨機值每次執行都不同。第 1 和第 4 個是同一個檔案，兩次的 sha256 相同。</div>
</div>
```

9.1 MB 那個請求，伺服器 log 寫的是 `Request body too large. The max request body size is 6291456 bytes.`。如果 API 前面還有 nginx 之類的反向代理，它也有自己的上限（nginx 的 `client_max_body_size` 預設 1 MB），要一起調成一致；這部分本文沒有架設驗證。

## 決定二：檔名由系統產生，原始檔名只存在資料表

存檔用 `年/月/隨機值.副檔名`，同名覆蓋就不可能發生，`FileMode.CreateNew` 再保證萬一撞名也只會報錯、不會蓋掉。上表第 4 個檔案的檔名帶了 `../../`，因為存檔根本用不到它，就不用擔心路徑被帶到別的資料夾；`DisplayName` 只取最後的檔名，留給後台顯示。

存放位置放在 `wwwroot` 外面。檔案不在網站目錄裡，就算有人上傳了能執行的檔案，也沒有網址能直接打開它；前台要顯示圖片，由程式依資料表的紀錄讀檔回傳。

每個檔案在資料表裡有一筆紀錄：

```sql
CREATE TABLE uploaded_files (
  id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  storage_key   VARCHAR(80)  NOT NULL,            -- 2026/12/7c50ae57....jpg，系統產生
  original_name VARCHAR(100) NOT NULL,            -- 只拿來顯示，不拿來存檔
  content_type  VARCHAR(30)  NOT NULL,
  size_bytes    INT UNSIGNED NOT NULL,
  sha256        CHAR(64)     NOT NULL,
  status        ENUM('pending','attached','deleted','purged') NOT NULL DEFAULT 'pending',
  uploaded_by   INT UNSIGNED NOT NULL,
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  status_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_storage_key (storage_key),
  KEY ix_status (status, status_at)
);
CREATE TABLE products (
  id            INT PRIMARY KEY,
  name          VARCHAR(100) NOT NULL,
  image_file_id BIGINT UNSIGNED NULL,
  CONSTRAINT fk_products_image FOREIGN KEY (image_file_id) REFERENCES uploaded_files(id)
);
```

商品改存 `image_file_id`，外鍵讓「商品指向一個不存在的檔案紀錄」寫不進去。`sha256` 可以拿來找重複上傳的同一張圖，日後要查「這張圖是誰、什麼時候傳的」也有地方查。

## 決定三：上傳先記成 pending，按下儲存才掛上去

選圖就上傳的體驗可以保留（使用者能先看到預覽），但上傳完只是 `pending`。按下儲存時，在同一個交易裡把新圖改成 `attached`、舊圖改成 `deleted`：

```sql
DELIMITER //
-- 儲存商品表單時才把圖「掛上去」；舊圖標成 deleted，不直接刪檔
CREATE OR REPLACE PROCEDURE save_product_image(IN p_product INT, IN p_file BIGINT, IN p_user INT, IN p_now DATETIME)
BEGIN
  DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
  START TRANSACTION;
  -- 只能用自己剛上傳、還沒被用掉的檔案
  UPDATE uploaded_files SET status = 'attached', status_at = p_now
   WHERE id = p_file AND status = 'pending' AND uploaded_by = p_user;
  IF ROW_COUNT() = 0 THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '檔案不存在、已被使用或不是這位使用者上傳的';
  END IF;
  -- 原本的圖改成 deleted，等清理排程處理
  UPDATE uploaded_files f JOIN products p ON p.image_file_id = f.id
     SET f.status = 'deleted', f.status_at = p_now
   WHERE p.id = p_product AND f.id <> p_file;
  UPDATE products SET image_file_id = p_file WHERE id = p_product;
  COMMIT;
END //
DELIMITER ;
```

示範寫成預存程序，是為了直接在 MariaDB 執行；寫在應用程式的交易裡也是同樣三步。刪除商品時，同樣先把它的圖改成 `deleted` 再刪資料列。用別人上傳的檔案 id 去存，會被擋下來：

```text
$ mysql shop_v2 -e "CALL save_product_image(1, 1, 2, NOW());"
ERROR 1644 (45000) at line 1: 檔案不存在、已被使用或不是這位使用者上傳的
```

每個檔案的一生就變成四個狀態：

```mermaid caption="每個上傳檔案都有狀態；清理排程只處理 pending 太久與 deleted 太久的"
stateDiagram-v2
    [*] --> pending: 上傳成功
    pending --> attached: 按下儲存
    pending --> purged: 超過 1 天沒儲存
    attached --> deleted: 換圖或刪除商品
    deleted --> purged: 超過 7 天
    purged --> [*]: 隔離 30 天後刪除
```

`deleted` 多等 7 天，是留給「刪錯了要救回來」的時間；長短依你的使用情況決定。

## 決定四：清理排程，先隔離、再刪除

用模擬資料跑這套設計兩週：324 個檔案，`attached` 170、`pending` 103、`deleted` 51。每晚的清理先撈候選：

```sql
-- 清理候選：放棄的上傳超過 1 天、標記刪除超過 7 天，而且沒有任何商品還指著它
SELECT f.id, f.storage_key
  FROM uploaded_files f
 WHERE ((f.status = 'pending' AND f.created_at < @now - INTERVAL 1 DAY)
     OR (f.status = 'deleted' AND f.status_at  < @now - INTERVAL 7 DAY))
   AND NOT EXISTS (SELECT 1 FROM products p WHERE p.image_file_id = f.id)
 ORDER BY f.id;
```

最後那個 `NOT EXISTS` 不是多餘的。示範資料裡放了一筆被舊維護腳本誤標成 `deleted`、其實還在用的圖，用這段查詢就找得到：

```sql
SELECT f.id, f.status, f.status_at, p.id AS product_id
  FROM uploaded_files f JOIN products p ON p.image_file_id = f.id
 WHERE f.status <> 'attached';
```

```text
+----+---------+---------------------+------------+
| id | status  | status_at           | product_id |
+----+---------+---------------------+------------+
| 48 | deleted | 2026-12-06 23:10:00 |          5 |
+----+---------+---------------------+------------+
```

狀態欄寫錯，靠 `NOT EXISTS` 擋住，不會刪到商品 5 的圖。這段查詢也適合每天跑一次，有結果就通知負責人。

候選清單交給清理程式，移到依日期分的隔離資料夾，不直接刪（節錄）：

```csharp
foreach (var c in File.ReadLines(listTsv).Select(l => l.Split('\t')))
{
    var src = Path.Combine(root, c[1]);
    var fi = new FileInfo(src);
    if (!fi.Exists) { gone++; continue; }
    // 舊系統同名會覆蓋：列清單之後被重新上傳的檔案，跳過
    if (c.Length > 2 && fi.LastWriteTimeUtc.Ticks != long.Parse(c[2])) { changed++; Console.WriteLine($"  跳過 {c[1]}：列清單後被改過"); continue; }
    moved++; bytes += fi.Length; movedIds.Add(c[0]);
    if (!apply) continue;
    var dst = Path.Combine(dayDir, c[1]);
    Directory.CreateDirectory(Path.GetDirectoryName(dst)!);
    File.Move(src, dst);
}
```

先不加 `--apply` 跑一次（dry-run）看數字，確認合理再真的搬。移走的 id 再用一行 `UPDATE` 改成 `purged`。

隔離區要用「資料夾名稱的日期」判斷什麼時候刪，不能用檔案的修改時間。`File.Move` 在同一個磁碟上搬檔，修改時間不會變：示範裡那個 `IMG_2231.MOV` 搬進隔離區後，修改時間還是 2025-04-11，用 `find -mtime +30 -delete` 清隔離區，它會在搬進來的當天就被刪掉。所以刪除這一步看資料夾名稱：

```bash
#!/bin/bash
# 隔離區依「移進來的日期」分資料夾；看資料夾名稱刪 30 天前的，不看檔案的修改時間
root=${1:-/var/app-data/quarantine}
cutoff=$(date -d "${2:-today} -30 days" +%F)
for d in "$root"/*/; do
  name=$(basename "$d")
  [[ "$name" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ && "$name" < "$cutoff" ]] && rm -rf -- "$d" && echo "刪除 $name"
done
```

## 舊資料夾怎麼收尾

新設計上線後，舊的 `uploads` 還是要處理。同一支清理程式也能用在這裡：盤點程式把「沒被引用、超過 90 天」的檔案寫成清單，第三欄記下列清單當下的修改時間。舊系統在清理期間還在跑，同名上傳會覆蓋檔案，所以清理程式會跳過「列清單之後被改過」的檔案。示範裡在 dry-run 和真的搬之間，模擬有人重新上傳了 `IMG_2206.jpg` 並掛到一個商品上：

```figure caption="實際執行結果：新設計的每晚清理，與舊資料夾的一次性收尾" width="720"
<div style="font-family:var(--mono);font-size:14px;line-height:1.8;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD"># 新設計：每晚清理（候選 126 筆）</div>
<div style="color:#8FA3AD">$ dotnet run -- cleanup app-data/uploads quarantine cand.tsv --apply</div>
<div>清單 126 筆</div>
<div style="background:rgba(47,127,120,.30);border-left:3px solid #2F7F78;margin:0 -12px;padding:0 9px;color:#fff;">&nbsp;&nbsp;已移到 quarantine/2026-12-18/&nbsp;&nbsp;&nbsp;&nbsp;125 個&nbsp;&nbsp;&nbsp;&nbsp;296.0 MB</div>
<div style="border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;">&nbsp;&nbsp;檔案已不存在&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;1 個</div>
<div>&nbsp;</div>
<div style="color:#8FA3AD"># 舊資料夾：沒被引用、超過 90 天（清單 2,191 筆）</div>
<div style="color:#8FA3AD">$ dotnet run -- cleanup wwwroot/uploads quarantine-legacy orphans.tsv --apply</div>
<div style="border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;">&nbsp;&nbsp;跳過 IMG_2206.jpg：列清單後被改過</div>
<div>清單 2191 筆</div>
<div style="background:rgba(47,127,120,.30);border-left:3px solid #2F7F78;margin:0 -12px;padding:0 9px;color:#fff;">&nbsp;&nbsp;已移到 quarantine-legacy/2026-12-18/&nbsp;&nbsp;2,190 個&nbsp;&nbsp;7,243.2 MB</div>
<div>&nbsp;&nbsp;列清單後被改過&nbsp;&nbsp;&nbsp;1 個（沒有移動）</div>
<div>&nbsp;</div>
<div style="color:#8FA3AD">$ dotnet run -- audit wwwroot/uploads refs.tsv</div>
<div style="display:grid;grid-template-columns:11em 5em auto;"><span>uploads 檔案</span><span style="text-align:right">1,603 個</span><span>&nbsp;&nbsp;5.2 GB</span></div>
<div style="display:grid;grid-template-columns:11em 5em auto;"><span>被商品引用</span><span style="text-align:right">1,237 個</span><span>&nbsp;&nbsp;4.0 GB</span></div>
<div style="display:grid;grid-template-columns:11em 5em auto;"><span>沒有被引用</span><span style="text-align:right">366 個</span><span>&nbsp;&nbsp;1.2 GB</span></div>
<div style="display:grid;grid-template-columns:11em 5em auto;"><span>&nbsp;&nbsp;其中超過 90 天</span><span style="text-align:right">0 個</span><span>&nbsp;&nbsp;0.0 GB</span></div>
</div>
```

新設計那邊「檔案已不存在」的 1 筆，是示範裡故意在程式之外手動刪掉的。實際遇到時要先查是誰動了檔案，確認後再一樣改成 `purged`。

舊資料夾從 12.3 GB 降到 5.2 GB，`test.php` 也跟著移出網站目錄。被引用的檔案從 1,236 變成 1,237，就是那張被重新上傳的 `IMG_2206.jpg`，它沒有被搬走。剩下幾件事程式沒辦法自己決定，要列給負責上架的人：

- **37 組共用同一個檔的商品**（清理後剩 96 個商品）：只有一個商品的圖是對的，其他要重新上傳。
- **16 個指向不存在檔案的商品**：要從備份找回，或重新上傳。
- **112 個正在使用的 HEIC**：轉成 JPG 後重新掛上。
- **90 天內的 366 個沒被引用的檔案**：等之後的排程處理，或確認後一起移走。

舊檔案都搬到新的存放位置、寫進 `uploaded_files` 之後，舊的 `uploads` 資料夾就可以整個退場。這段搬移本文沒有示範。

## 學到什麼

- **檔案有沒有人用，只能拿檔案和資料表比。** 只看大小或日期就刪，示範裡就刪掉了 16 個還在用的檔案。
- **不要用使用者給的檔名存檔。** 同名覆蓋、路徑跳脫都從這裡來；檔名由系統產生，原始檔名只存在資料表給人看。
- **類型看內容，不看副檔名；大小前後端都要擋。** 前端只是提醒，後端才算數，而且要在讀完整個請求之前就拒絕。
- **每個檔案都要有狀態。** 上傳、掛上、換掉、清掉，各記一次，清理排程才有依據，不用猜。
- **清理先隔離、再刪除，刪除看資料夾日期。** 搬檔不會改修改時間，用 `-mtime` 清隔離區會把剛搬進來的檔案馬上刪掉。

如果你的系統也有上傳資料夾越長越大、商品圖互相蓋掉的情況，問達工作室可以先把檔案和資料表對一次，找出哪些能清、哪些要人工處理，再把上傳改成檔名由系統產生、每個檔案有狀態、能安全清理的寫法。

> 本文的盤點與清理程式（C# 主控台程式）、上傳 API（ASP.NET Core minimal API）、資料表與預存程序、候選與檢查查詢、隔離區刪除腳本，都在 Ubuntu 24.04 沙盒（.NET 8.0.134 SDK、MariaDB 10.11.14）上實際執行過，文中的輸出與實際輸出相同；兩張終端機結果圖與 API 結果表是把實際輸出重排成圖片，數字未更動，API 結果表的存檔名稱有縮寫。前端的大小檢查用 Playwright 內建的 Chromium 實際執行過。舊資料夾與新設計兩週的資料，是用 Python 腳本模擬操作產生的虛構資料；檔案只有開頭幾個 byte 是真的格式標頭，大小是檔案長度，不是真的圖片。「舊寫法」的 Controller 是示意，沒有實際執行。呼叫預存程序的錯誤輸出，省略了 mysql 在錯誤前重複印出的查詢句。示範上傳 API 沒有連資料庫，`uploaded_files` 的寫入與商品 `image_file_id` 改用 SQL 直接執行。前台依資料表讀檔回傳圖片的端點沒有實作；nginx 的上傳上限、HEIC 的瀏覽器支援度、舊檔搬到新存放位置的做法，本文沒有實際驗證。
