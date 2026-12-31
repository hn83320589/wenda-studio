---
title: 錯誤通知信一年沒響過，對帳檔卻已經 9 天沒產生：錯誤信寫在 catch 裡，排程卡住、沒啟動、被強制結束都不會寄
date: 2026-12-31
category: 維護與預防
summary: 一家網路商店的夜間對帳檔匯出，從 12/15 起就沒有再產生檔案，錯誤通知信箱卻一封信也沒收到，直到會計 9 天後來問才發現。這篇用示範情境重現：程式卡在等一個不會回應的連線，之後每晚的排程都被 flock 安靜地略過；錯誤信寫在 catch 裡，程式沒跑到 catch 就不會寄。文中示範替排程加上心跳紀錄與最長執行時間，再用一支獨立的檢查程式，列出卡住、失敗、逾期、筆數異常與中斷過的排程，並說明檢查程式本身怎麼避免跟著一起沒了。C# 程式與 shell 指令都在沙盒實際執行過。
---

一家網路商店的主機上跑著幾支排程：每天凌晨兩點把前一天的訂單匯出成對帳檔，放進會計的共用資料夾；每 15 分鐘把新訂單同步到物流；每小時匯入一次供應商的庫存。每支程式都包了 try/catch，失敗就寄信到工程師的信箱。這個信箱一年多沒響過，大家都覺得排程很穩。

12 月 23 日，會計來問：「12 月 15 日之後的對帳檔怎麼都沒有？」工程師翻了錯誤通知信箱，一封都沒有。登入主機用 `ps` 一看，有一支 12 月 15 日凌晨兩點開始的匯出程式，到現在還在跑。

以下的系統名稱、帳號、時間都是虛構的示範情境。文中的 C# 程式在 Ubuntu 24.04 沙盒以 .NET 8（SDK 8.0.134、runtime 8.0.34）實際執行，shell 指令用 bash 5.2.21、flock（util-linux 2.39.3）與 GNU coreutils 9.4 的 `timeout` 實際執行，輸出與文中相同；輸出裡的日期時間是沙盒執行當下的時間。

## 錯誤信要寄出來，得先過五關

原本的匯出程式長這樣。示範版把真正的查詢換成四種可以切換的情況，寄信改成寫進 `mail.log`：

```csharp
// 夜間對帳檔匯出：原本的寫法（示範版）
// 參數：ok 正常、throw 寫檔失敗、hang 卡在等外部資源、empty 查到 0 筆
var mode = args.Length > 0 ? args[0] : "ok";
try
{
    int rows = Export(mode);
    Console.WriteLine($"{DateTime.Now:HH:mm:ss} 匯出完成，共 {rows} 筆");
    return 0;
}
catch (Exception ex)
{
    SendErrorMail($"對帳檔匯出失敗：{ex.Message}");
    return 1;
}

static int Export(string mode)
{
    var folder = mode == "throw" ? "/mnt/accounting" : "out";   // throw：共用資料夾沒掛上
    int rows = mode switch { "empty" => 0, _ => 312 };          // empty：查詢條件寫錯，查到 0 筆
    if (mode == "hang") Thread.Sleep(Timeout.Infinite);         // hang：等一個不會回應的連線，沒有逾時
    File.WriteAllText(Path.Combine(folder, $"recon-{DateTime.Now:yyyyMMdd}.csv"), $"rows={rows}\n");
    return rows;
}

static void SendErrorMail(string body)
{
    // 示範用：寫進 mail.log 代替真的寄信
    File.AppendAllText("mail.log", $"{DateTime.Now:yyyy-MM-dd HH:mm:ss} 寄出錯誤通知：{body}\n");
}
```

這種寫法有一個沒說出口的前提：出事的時候，程式一定會走到 catch。實際上一封錯誤信要寄出來，得先過五關，任何一關沒過，信箱都是安靜的：

```mermaid caption="一封錯誤信要寄出來的五關：五關全過才會收到信"
flowchart TD
    A["排程時間到"] --> B{"1. 排程有啟動程式？"}
    B -- 否 --> X["沒有任何通知"]
    B -- 是 --> C{"2. 程式沒有卡住？"}
    C -- 否 --> X
    C -- 是 --> D{"3. 沒被強制結束？"}
    D -- 否 --> X
    D -- 是 --> E{"4. 有丟出例外？"}
    E -- "否（例如查到 0 筆）" --> Y["結束代碼 0<br/>看起來一切正常"]
    E -- 是 --> F{"5. catch 裡的寄信成功？"}
    F -- 否 --> X
    F -- 是 --> G["收到錯誤信"]
    style X fill:#F6D5CF,stroke:#B03A2E
    style Y fill:#F6D5CF,stroke:#B03A2E
    style G fill:#DCEAE7,stroke:#2F7F78
```

## 重現：五種情況，只寄出一封信

在主機上把四種情況各跑一次。卡住的那次用 `timeout -s KILL` 在 5 秒後強制結束，模擬主機記憶體不足被系統砍掉，或有人看它跑太久直接 kill 掉：

```bash
$ ./daily-export ok;    echo "exit=$?"
09:07:21 匯出完成，共 312 筆
exit=0
$ ./daily-export empty; echo "exit=$?"
09:07:22 匯出完成，共 0 筆
exit=0
$ ./daily-export throw; echo "exit=$?"
exit=1
$ timeout -s KILL 5 ./daily-export hang; echo "exit=$?"
Killed
exit=137
$ cat mail.log
2026-12-31 09:07:22 寄出錯誤通知：對帳檔匯出失敗：Could not find a part of the path '/mnt/accounting/recon-20261231.csv'.
```

只有 `throw` 那次寄出了信：

- `empty`：查詢條件寫錯、查到 0 筆，程式照樣寫出檔案，結束代碼 0。從排程的角度看，這是一次成功的執行。
- `hang` 被強制結束：SIGKILL 沒辦法被程式攔下來，catch 沒有機會執行。結束代碼 137 是 128 加上 SIGKILL 的訊號編號 9。

第五種情況出在排程設定。這台主機的 crontab 用 `flock -n` 確保同一時間只跑一支，避免前一晚還沒跑完、下一晚又開一支，兩支同時寫同一個檔案（下面是設定內容，沒有實際讓 cron 執行）：

```cron
0 2 * * * cd /srv/jobs/daily-export && flock -n /tmp/daily-export.lock ./daily-export
```

它擋住了重複執行，也讓「卡住一次」變成「之後每天都不跑」。用同樣的指令模擬：先在背景開一支會卡住的，再開一支正常的：

```bash
$ flock -n /tmp/daily-export.lock ./daily-export hang &
[1] 9252
$ sleep 3
$ flock -n /tmp/daily-export.lock ./daily-export ok; echo "exit=$?"
exit=1
$ ls out/
recon-20261231.csv
$ ps -ww -o pid,lstart,etime,args -C dotnet
  PID                  STARTED     ELAPSED COMMAND
 9254 Thu Dec 31 09:07:26 2026       00:03 dotnet /srv/jobs/daily-export/bin/DailyExportV1.dll hang
```

第二次的 `flock -n` 拿不到鎖，什麼都沒印，直接以結束代碼 1 離開，匯出程式根本沒有啟動，也就沒有錯誤信。`out/` 裡只有前面 `ok`、`empty` 寫出的那個檔案。`ps` 的 `STARTED` 是卡住那支開始的時間；在這個示範情境裡，它從 12 月 15 日凌晨兩點一直等到 12 月 23 日被人發現，中間 8 個晚上的排程全被略過。

Windows 工作排程器也有兩個常見的情況：「如果工作已在執行中」預設是不啟動新的執行個體，效果和 `flock -n` 一樣；工作若設成「只在使用者登入時執行」，主機更新重開後沒有人登入，排程就不會跑。這兩點是依微軟文件的說明，沒有在沙盒實測。

```figure caption="實際執行結果整理：六種情況裡，只有「寫檔失敗」寄出了錯誤信（最後一列沒有實際執行）" width="720"
<div style="font-family:var(--sans);font-size:15px;text-align:left">
<div style="display:grid;grid-template-columns:2.1fr 0.9fr 0.9fr 2fr;border:2px solid #1B2B3A;border-radius:6px;overflow:hidden">
<div style="background:#1B2B3A;color:#fff;padding:8px 10px;font-weight:700">情況</div>
<div style="background:#1B2B3A;color:#fff;padding:8px 10px;font-weight:700">結束代碼</div>
<div style="background:#1B2B3A;color:#fff;padding:8px 10px;font-weight:700">錯誤信</div>
<div style="background:#1B2B3A;color:#fff;padding:8px 10px;font-weight:700">從外面看到的</div>
<div style="padding:8px 10px;border-top:1px solid #C9D2D6">正常 <span style="font-family:var(--mono);color:#5A6B75">ok</span></div><div style="padding:8px 10px;border-top:1px solid #C9D2D6;font-family:var(--mono)">0</div><div style="padding:8px 10px;border-top:1px solid #C9D2D6;color:#5A6B75">沒有</div><div style="padding:8px 10px;border-top:1px solid #C9D2D6">312 筆的對帳檔</div>
<div style="padding:8px 10px;border-top:1px solid #C9D2D6;background:#FBEDE9">查到 0 筆 <span style="font-family:var(--mono);color:#5A6B75">empty</span></div><div style="padding:8px 10px;border-top:1px solid #C9D2D6;background:#FBEDE9;font-family:var(--mono)">0</div><div style="padding:8px 10px;border-top:1px solid #C9D2D6;background:#FBEDE9;color:#B03A2E;font-weight:700">沒有</div><div style="padding:8px 10px;border-top:1px solid #C9D2D6;background:#FBEDE9">有檔案，但是 0 筆</div>
<div style="padding:8px 10px;border-top:1px solid #C9D2D6;background:#DCEAE7">寫檔失敗 <span style="font-family:var(--mono);color:#5A6B75">throw</span></div><div style="padding:8px 10px;border-top:1px solid #C9D2D6;background:#DCEAE7;font-family:var(--mono)">1</div><div style="padding:8px 10px;border-top:1px solid #C9D2D6;background:#DCEAE7;color:#2F7F78;font-weight:700">寄出 1 封</div><div style="padding:8px 10px;border-top:1px solid #C9D2D6;background:#DCEAE7">沒有檔案</div>
<div style="padding:8px 10px;border-top:1px solid #C9D2D6;background:#FBEDE9">卡住後被強制結束</div><div style="padding:8px 10px;border-top:1px solid #C9D2D6;background:#FBEDE9;font-family:var(--mono)">137</div><div style="padding:8px 10px;border-top:1px solid #C9D2D6;background:#FBEDE9;color:#B03A2E;font-weight:700">沒有</div><div style="padding:8px 10px;border-top:1px solid #C9D2D6;background:#FBEDE9">沒有檔案</div>
<div style="padding:8px 10px;border-top:1px solid #C9D2D6;background:#FBEDE9">上一次還卡著，被 <span style="font-family:var(--mono)">flock -n</span> 略過</div><div style="padding:8px 10px;border-top:1px solid #C9D2D6;background:#FBEDE9;font-family:var(--mono)">1</div><div style="padding:8px 10px;border-top:1px solid #C9D2D6;background:#FBEDE9;color:#B03A2E;font-weight:700">沒有</div><div style="padding:8px 10px;border-top:1px solid #C9D2D6;background:#FBEDE9">沒有檔案，程式沒啟動</div>
<div style="padding:8px 10px;border-top:1px solid #C9D2D6;background:#FBEDE9">排程沒啟動（主機重開、排程被停用）</div><div style="padding:8px 10px;border-top:1px solid #C9D2D6;background:#FBEDE9;color:#5A6B75">沒有</div><div style="padding:8px 10px;border-top:1px solid #C9D2D6;background:#FBEDE9;color:#B03A2E;font-weight:700">沒有</div><div style="padding:8px 10px;border-top:1px solid #C9D2D6;background:#FBEDE9">什麼都沒有</div>
</div>
</div>
```

## 換個問法：「上一次成功是什麼時候？」

錯誤信回答的是「有沒有出錯」，可是上面大部分的情況，程式根本沒有機會出錯。比較可靠的問法反過來：每支排程上一次成功是什麼時候、成功時處理了幾筆、有沒有開始了卻沒有結束的。

要回答這三件事，程式要自己留下紀錄，也就是心跳：開始時寫一筆 `start`，結束時寫 `done`（附筆數）或 `fail`（附錯誤），用同一個執行編號串起來。示範寫進一個 JSON Lines 檔案，一行一筆；實務上寫進資料庫的一張表也可以，後面檢查的邏輯一樣。

同時補上最長執行時間：用 `CancellationTokenSource` 設 30 分鐘，等待的地方帶著這個 token，時間到就丟出 `OperationCanceledException`。原本永遠等不完的「卡住」，就變成一次會進 catch、會寄信的「失敗」。

```csharp
// 夜間對帳檔匯出：加上心跳紀錄與最長執行時間（示範版）
using System.Globalization;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;

const string Job = "daily-export";
var mode = args.Length > 0 ? args[0] : "ok";
var runId = Guid.NewGuid().ToString("N")[..8];
var maxRun = TimeSpan.FromSeconds(int.Parse(Environment.GetEnvironmentVariable("MAX_RUN_SECONDS") ?? "1800"));
using var cts = new CancellationTokenSource(maxRun);   // 整支程式最多跑 30 分鐘

Heartbeat.Write(Job, runId, "start");
try
{
    int rows = Export(mode, cts.Token);
    Heartbeat.Write(Job, runId, "done", rows: rows);
    Console.WriteLine($"{DateTime.Now:HH:mm:ss} 匯出完成，共 {rows} 筆");
    return 0;
}
catch (Exception ex)
{
    var msg = ex is OperationCanceledException ? $"超過最長執行時間 {maxRun.TotalSeconds} 秒" : ex.Message;
    Heartbeat.Write(Job, runId, "fail", error: msg);
    try { SendErrorMail($"對帳檔匯出失敗：{msg}"); }
    catch (Exception mailEx) { Console.Error.WriteLine($"錯誤通知寄送失敗：{mailEx.Message}"); }
    return 1;
}

static int Export(string mode, CancellationToken token)
{
    var folder = mode == "throw" ? "/mnt/accounting" : "out";
    int rows = mode switch { "empty" => 0, _ => 312 };
    if (mode == "hang") Task.Delay(Timeout.Infinite, token).Wait(token);   // 等待時看得到取消
    File.WriteAllText(Path.Combine(folder, $"recon-{DateTime.Now:yyyyMMdd}.csv"), $"rows={rows}\n");
    return rows;
}

static void SendErrorMail(string body) =>
    File.AppendAllText("mail.log", $"{DateTime.Now:yyyy-MM-dd HH:mm:ss} 寄出錯誤通知：{body}\n");

static class Heartbeat
{
    static readonly string FilePath = Environment.GetEnvironmentVariable("HEARTBEAT_FILE") ?? "heartbeat.jsonl";
    static readonly JsonSerializerOptions Opts = new()
    {
        Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,   // rows、error 沒有值就不寫
    };

    public static void Write(string job, string run, string evt, int? rows = null, string? error = null)
    {
        var at = DateTimeOffset.Now.ToString("yyyy-MM-ddTHH:mm:sszzz", CultureInfo.InvariantCulture);
        var line = JsonSerializer.Serialize(new { at, job, run, evt, rows, error }, Opts);
        try { File.AppendAllText(FilePath, line + "\n"); }
        catch (Exception ex) { Console.Error.WriteLine($"心跳寫入失敗：{ex.Message}"); }  // 寫不進去也不影響工作，檢查程式會發現沒有紀錄
    }
}
```

兩個小地方：寄信包在自己的 try/catch 裡，寄信失敗時才不會蓋掉原本的錯誤；心跳寫不進去時只印到 stderr，不讓它拖垮匯出本身，反正少了紀錄，後面的檢查程式一樣會發現。

示範時用環境變數把最長執行時間縮成 3 秒，同樣跑一輪。`hang` 跑兩次：一次讓它自己逾時，一次在 2 秒時就強制結束：

```bash
$ export MAX_RUN_SECONDS=3
$ ./daily-export ok;    echo "exit=$?"
09:09:29 匯出完成，共 312 筆
exit=0
$ ./daily-export empty; echo "exit=$?"
09:09:30 匯出完成，共 0 筆
exit=0
$ ./daily-export throw; echo "exit=$?"
exit=1
$ ./daily-export hang;  echo "exit=$?"
exit=1
$ timeout -s KILL 2 ./daily-export hang; echo "exit=$?"
Killed
exit=137
$ cat mail.log
2026-12-31 09:09:30 寄出錯誤通知：對帳檔匯出失敗：Could not find a part of the path '/mnt/accounting/recon-20261231.csv'.
2026-12-31 09:09:33 寄出錯誤通知：對帳檔匯出失敗：超過最長執行時間 3 秒
$ cat heartbeat.jsonl
{"at":"2026-12-31T09:09:29+08:00","job":"daily-export","run":"9db80f01","evt":"start"}
{"at":"2026-12-31T09:09:29+08:00","job":"daily-export","run":"9db80f01","evt":"done","rows":312}
{"at":"2026-12-31T09:09:29+08:00","job":"daily-export","run":"13560b58","evt":"start"}
{"at":"2026-12-31T09:09:29+08:00","job":"daily-export","run":"13560b58","evt":"done","rows":0}
{"at":"2026-12-31T09:09:30+08:00","job":"daily-export","run":"07560876","evt":"start"}
{"at":"2026-12-31T09:09:30+08:00","job":"daily-export","run":"07560876","evt":"fail","error":"Could not find a part of the path '/mnt/accounting/recon-20261231.csv'."}
{"at":"2026-12-31T09:09:30+08:00","job":"daily-export","run":"43942ca7","evt":"start"}
{"at":"2026-12-31T09:09:33+08:00","job":"daily-export","run":"43942ca7","evt":"fail","error":"超過最長執行時間 3 秒"}
{"at":"2026-12-31T09:09:33+08:00","job":"daily-export","run":"c656048a","evt":"start"}
```

看心跳紀錄，每一次發生了什麼都查得到：

- 自己逾時的那次（`43942ca7`）3 秒後被時限中斷，寫了 `fail`，也寄了信。
- 被強制結束的那次（`c656048a`）只有 `start`，沒有 `done` 也沒有 `fail`。程式沒辦法替這種情況寄信，但留下了「開始了、沒結束」的痕跡。
- 0 筆的那次（`13560b58`）是 `done`，`rows` 是 0。

被強制結束、查到 0 筆，還有完全沒啟動的情況，程式自己都不會寄信；沒啟動的那種，心跳紀錄裡更是什麼都沒有。這些只能靠另一支程式從外面看。

## 一支獨立的檢查程式

檢查程式讀兩樣東西：每支排程「應該怎樣」的設定，和心跳紀錄。設定檔 `jobs.json` 長這樣：

```json
[
  { "job": "daily-export",  "name": "對帳檔匯出",     "everyMinutes": 1440, "graceMinutes": 60, "maxRunMinutes": 30 },
  { "job": "order-sync",    "name": "訂單同步物流",   "everyMinutes": 15,   "graceMinutes": 15, "maxRunMinutes": 10 },
  { "job": "stock-import",  "name": "供應商庫存匯入", "everyMinutes": 60,   "graceMinutes": 30, "maxRunMinutes": 20, "minRows": 1, "lowRunsInARow": 3 },
  { "job": "points-notice", "name": "點數到期通知",   "everyMinutes": 1440, "graceMinutes": 60, "maxRunMinutes": 30 },
  { "job": "db-backup",     "name": "資料庫備份",     "everyMinutes": 1440, "graceMinutes": 60, "maxRunMinutes": 60 }
]
```

`everyMinutes` 是多久該成功一次；`graceMinutes` 是寬限時間，排程本身要跑一陣子，不能時間一過就叫；`maxRunMinutes` 是最長執行時間。`minRows`、`lowRunsInARow` 是筆數下限：供應商庫存連續 3 次成功都不到 1 筆，就該有人看一下。筆數下限要挑著設，像訂單同步，半夜沒有新訂單本來就是 0 筆，設了只會一直誤報。

檢查程式本身：

```csharp
// 排程狀態檢查：讀心跳紀錄，找出卡住、失敗、逾期、筆數異常、沒有結束紀錄的排程（示範版）
using System.Globalization;
using System.Text.Json;

var now = args.Length == 2 && args[0] == "--now"
    ? DateTimeOffset.Parse(args[1], CultureInfo.InvariantCulture)
    : DateTimeOffset.Now;
var opts = new JsonSerializerOptions { PropertyNameCaseInsensitive = true };
var rules = JsonSerializer.Deserialize<List<Rule>>(File.ReadAllText("jobs.json"), opts)!;
var beats = File.ReadLines(Environment.GetEnvironmentVariable("HEARTBEAT_FILE") ?? "heartbeat.jsonl")
    .Where(l => l.Trim().Length > 0)
    .Select(l => JsonSerializer.Deserialize<Beat>(l, opts)!)
    .Where(b => b.At <= now)
    .OrderBy(b => b.At)
    .ToList();

var results = rules.Select(r => Check(r, beats.Where(b => b.Job == r.Job).ToList(), now)).ToList();
int bad = results.Count(x => x.Status != "正常");
Console.WriteLine($"排程狀態 {now:yyyy-MM-dd HH:mm}：共 {rules.Count} 支，{bad} 支需要處理");
foreach (var x in results)
    Console.WriteLine($"[{x.Status}] {x.Name}｜上次成功 {x.LastOk}" + (x.Note == "" ? "" : $"｜{x.Note}"));
return bad == 0 ? 0 : 1;

static Result Check(Rule r, List<Beat> b, DateTimeOffset now)
{
    var ended = b.Where(x => x.Evt is "done" or "fail").Select(x => x.Run).ToHashSet();
    var lastStart = b.LastOrDefault(x => x.Evt == "start");
    var lastEnd = b.LastOrDefault(x => x.Evt is "done" or "fail");
    var lastDone = b.LastOrDefault(x => x.Evt == "done");
    var okText = lastDone is null ? "沒有紀錄" : lastDone.At.ToString("MM-dd HH:mm");
    Result R(string status, string note) => new(status, r.Name, okText, note);

    // 1. 卡住：最近一次開始了、還沒結束，而且超過最長執行時間
    if (lastStart is not null && !ended.Contains(lastStart.Run) && now - lastStart.At > TimeSpan.FromMinutes(r.MaxRunMinutes))
        return R("卡住", $"{lastStart.At:MM-dd HH:mm} 開始的那次 {Span(now - lastStart.At)}沒有結束，上限 {r.MaxRunMinutes} 分鐘");

    // 2. 失敗：最近一次結束是失敗
    if (lastEnd?.Evt == "fail")
        return R("失敗", $"{lastEnd.At:MM-dd HH:mm} 失敗：{lastEnd.Error}");

    // 3. 逾期：太久沒有成功（包含從來沒有啟動過）
    if (lastDone is null || now - lastDone.At > TimeSpan.FromMinutes(r.EveryMinutes + r.GraceMinutes))
        return R("逾期", lastDone is null ? "從來沒有成功紀錄" : $"應該{Every(r.EveryMinutes)}成功一次，已經 {Span(now - lastDone.At)}沒有成功");

    // 4. 跑了卻沒做事：最近 N 次成功的筆數都低於下限
    if (r.MinRows is int min)
    {
        var recent = b.Where(x => x.Evt == "done").TakeLast(r.LowRunsInARow).ToList();
        if (recent.Count == r.LowRunsInARow && recent.All(x => (x.Rows ?? 0) < min))
        {
            var normal = b.LastOrDefault(x => x.Evt == "done" && (x.Rows ?? 0) >= min);
            return R("筆數", $"最近 {recent.Count} 次成功都只有 {string.Join("、", recent.Select(x => x.Rows ?? 0))} 筆"
                + (normal is null ? "" : $"，{normal.At:MM-dd HH:mm} 那次是 {normal.Rows} 筆"));
        }
    }

    // 5. 中斷過：24 小時內有開始、沒有結束，後面又有新的執行（被強制結束或主機重開）
    var orphans = b.Where(x => x.Evt == "start" && x != lastStart && !ended.Contains(x.Run) && now - x.At < TimeSpan.FromHours(24)).ToList();
    if (orphans.Count > 0)
        return R("中斷", $"24 小時內有 {orphans.Count} 次沒有結束紀錄（{string.Join("、", orphans.Select(x => x.At.ToString("HH:mm")))} 開始），可能被強制結束");

    return R("正常", "");
}

static string Span(TimeSpan t) =>
    t.TotalDays >= 1 ? $"{(int)t.TotalDays} 天 {t.Hours} 小時" :
    t.TotalHours >= 1 ? $"{(int)t.TotalHours} 小時 {t.Minutes} 分" : $"{(int)t.TotalMinutes} 分鐘";

static string Every(int minutes) =>
    minutes == 1440 ? "每天" : minutes == 60 ? "每小時" : $"每 {minutes} 分鐘";

record Rule(string Job, string Name, int EveryMinutes, int GraceMinutes, int MaxRunMinutes, int? MinRows, int LowRunsInARow = 3);
record Beat(DateTimeOffset At, string Job, string Run, string Evt, int? Rows, string? Error);
record Result(string Status, string Name, string LastOk, string Note);
```

判斷的順序有它的道理。卡住擺第一，因為卡住的排程之後不會再有新紀錄，不先看它，後面每一條都會誤判成別的狀況。接著看最近一次是不是失敗，再看是不是太久沒成功；確定有在成功，才看筆數。最後一條找的是「開始了沒結束、後面又有新的執行」：通常是程式被強制結束或主機重開過，下一次排程照常跑了，不會一直卡著，但原因值得查。

結束代碼也有用途：全部正常回 0，有任何一支要處理就回 1，外面的 cron 可以用它決定要不要寄信。

### 如果 12 月 15 日早上就有這支檢查

示範資料用一支小 Python 程式產生，涵蓋 12 月 10 日到 12 月 15 日早上九點、五支排程共 270 筆心跳，刻意把四種狀況放在同一天。用 `--now` 指定檢查時間：

```bash
$ ../job-check --now 2026-12-15T09:00:00+08:00; echo "exit=$?"
排程狀態 2026-12-15 09:00：共 5 支，4 支需要處理
[卡住] 對帳檔匯出｜上次成功 12-14 02:03｜12-15 02:00 開始的那次 6 小時 59 分沒有結束，上限 30 分鐘
[中斷] 訂單同步物流｜上次成功 12-15 08:45｜24 小時內有 1 次沒有結束紀錄（03:15 開始），可能被強制結束
[筆數] 供應商庫存匯入｜上次成功 12-15 08:06｜最近 3 次成功都只有 0、0、0 筆，12-15 05:05 那次是 247 筆
[逾期] 點數到期通知｜上次成功 12-13 06:00｜應該每天成功一次，已經 2 天 2 小時沒有成功
[正常] 資料庫備份｜上次成功 12-15 03:11
exit=1
```

```figure caption="實際執行結果整理：12 月 15 日早上九點的排程狀態，對帳檔卡住的事當天早上就會知道" width="720"
<div style="font-family:var(--sans);font-size:15px;text-align:left">
<div style="display:flex;justify-content:space-between;align-items:baseline;margin-bottom:10px">
<div style="font-size:18px;font-weight:700;color:#1B2B3A">排程狀態 2026-12-15 09:00</div>
<div style="color:#B03A2E;font-weight:700">5 支裡 4 支需要處理</div>
</div>
<div style="display:grid;grid-template-columns:72px 1fr;gap:8px">
<div style="background:#B03A2E;color:#fff;border-radius:6px;display:flex;align-items:center;justify-content:center;font-weight:700">卡住</div>
<div style="border:2px solid #B03A2E;background:#FBEDE9;border-radius:6px;padding:8px 12px"><b>對帳檔匯出</b>　<span style="color:#5A6B75">上次成功 12-14 02:03</span><br>12-15 02:00 開始的那次 6 小時 59 分沒有結束，上限 30 分鐘</div>
<div style="background:#B7791F;color:#fff;border-radius:6px;display:flex;align-items:center;justify-content:center;font-weight:700">中斷</div>
<div style="border:2px solid #B7791F;background:#FBF1DE;border-radius:6px;padding:8px 12px"><b>訂單同步物流</b>　<span style="color:#5A6B75">上次成功 12-15 08:45</span><br>24 小時內有 1 次沒有結束紀錄（03:15 開始）</div>
<div style="background:#B7791F;color:#fff;border-radius:6px;display:flex;align-items:center;justify-content:center;font-weight:700">筆數</div>
<div style="border:2px solid #B7791F;background:#FBF1DE;border-radius:6px;padding:8px 12px"><b>供應商庫存匯入</b>　<span style="color:#5A6B75">上次成功 12-15 08:06</span><br>最近 3 次成功都是 0 筆，05:05 那次是 247 筆</div>
<div style="background:#B03A2E;color:#fff;border-radius:6px;display:flex;align-items:center;justify-content:center;font-weight:700">逾期</div>
<div style="border:2px solid #B03A2E;background:#FBEDE9;border-radius:6px;padding:8px 12px"><b>點數到期通知</b>　<span style="color:#5A6B75">上次成功 12-13 06:00</span><br>應該每天成功一次，已經 2 天 2 小時沒有成功</div>
<div style="background:#2F7F78;color:#fff;border-radius:6px;display:flex;align-items:center;justify-content:center;font-weight:700">正常</div>
<div style="border:2px solid #2F7F78;background:#DCEAE7;border-radius:6px;padding:8px 12px"><b>資料庫備份</b>　<span style="color:#5A6B75">上次成功 12-15 03:11</span></div>
</div>
</div>
```

對帳檔卡住的事，會計要 9 天後才發現；有這支檢查，12 月 15 日早上就會知道。每種狀態的第一步不一樣：

- **卡住**：先用 `ps` 確認那支程式還在不在。還在，就看它最後一行 log 停在哪一步、在等誰，處理完再決定要不要結束它；已經不在了，代表它被強制結束、沒留下結束紀錄，照下一條的方向查。
- **中斷**：查那個時間點主機發生了什麼：有沒有重開、有沒有因為記憶體不足被系統砍掉（Linux 可以用 `journalctl -k` 或 `dmesg` 找 Out of memory 的紀錄）、有沒有人手動結束。
- **筆數**：程式成功了，問題多半在來源：供應商換了檔名、欄位改名、查詢條件的日期算錯。拿最後一次正常和第一次 0 筆之間的那段時間，去比對來源改了什麼。
- **逾期**：連 `start` 都沒有，問題在排程本身：crontab 那一行還在嗎、cron 服務有沒有在跑、主機是不是重開過、執行帳號的密碼是不是改了、`flock` 的鎖是不是還被誰拿著。
- **失敗**：原本的錯誤信應該已經寄出；沒收到的話，順便查寄信那段（寄信帳號的密碼、收件人是不是已經離職）。

檢查程式也可以直接讀上一節那份真的心跳紀錄。剛跑完、以及模擬 40 分鐘後再檢查：

```bash
$ ../job-check/job-check; echo "exit=$?"
排程狀態 2026-12-31 09:09：共 1 支，1 支需要處理
[失敗] 對帳檔匯出｜上次成功 12-31 09:09｜12-31 09:09 失敗：超過最長執行時間 3 秒
exit=1
$ ../job-check/job-check --now "$(date -d '+40 min' --iso-8601=seconds)"; echo "exit=$?"
排程狀態 2026-12-31 09:49：共 1 支，1 支需要處理
[卡住] 對帳檔匯出｜上次成功 12-31 09:09｜12-31 09:09 開始的那次 40 分鐘沒有結束，上限 30 分鐘
exit=1
```

剛跑完時，最後被強制結束的那次還在 30 分鐘的上限內，看到的是前一次逾時的「失敗」；40 分鐘後，那次超過上限仍沒有結束紀錄，就變成「卡住」。檢查程式分不出「還卡著」和「已經被砍掉」，所以卡住的第一步永遠是先 `ps`。

## 檢查程式自己，誰來看？

檢查程式如果和排程放在同一台主機、用同一個 cron，主機一掛、cron 一停，它也跟著不會跑，又回到「沒有消息」。幾個簡單的補法，挑一兩個做就好：

- **每天早上固定寄一封排程狀態，全部正常也寄。** 收件的人習慣每天看到它，哪天沒收到，本身就是警訊。
- **有狀況時另外寄。** 每 30 分鐘檢查一次，結束代碼不是 0 才寄。
- **放到另一台機器跑**，或用外部的心跳監控服務：排程每次成功就去打一個網址，太久沒被打，就由外面的服務通知你。

匯出排程本身也加一道外層的保險：`timeout` 在 35 分鐘時強制結束。程式裡的 30 分鐘時限管得到大部分的等待，萬一有一段沒有帶 token、時限管不到，外層的 `timeout` 還是會把它結束；這時心跳只有 `start`，隔天的檢查會標出來，之後的排程也不會再被 `flock` 擋住。

crontab 可以這樣排。心跳紀錄和 `jobs.json` 都放在 `/srv/jobs/job-check`，排程用環境變數 `HEARTBEAT_FILE` 指過去（以下設定沒有實際讓 cron 執行，`mail` 也沒有在沙盒寄出）：

```cron
HEARTBEAT_FILE=/srv/jobs/job-check/heartbeat.jsonl
# 對帳檔匯出：同時只跑一支，最多 35 分鐘
0 2 * * * cd /srv/jobs/daily-export && flock -n /tmp/daily-export.lock timeout -s KILL 35m ./daily-export
# 每天 08:30 寄排程狀態，全部正常也寄
30 8 * * * cd /srv/jobs/job-check && ./job-check | mail -s "每日排程狀態" ops@example.com
# 每 30 分鐘檢查一次，有需要處理的才寄
*/30 * * * * cd /srv/jobs/job-check && ./job-check > /tmp/job-check.txt || mail -s "排程需要處理" ops@example.com < /tmp/job-check.txt
```

## 排查流程

下次遇到「資料沒更新，但沒收到錯誤信」，可以照這個順序查：

```mermaid caption="資料沒更新、卻沒收到錯誤信時的排查順序"
flowchart TD
    A["資料沒更新<br/>但沒收到錯誤信"] --> B["看心跳紀錄：<br/>最近的 start、done、fail"]
    B --> C{"最近一次 start<br/>沒有結束紀錄？"}
    C -- 是 --> D{"ps 看得到<br/>那支程式？"}
    D -- 是 --> E["卡住：看 log 停在哪一步<br/>處理後再決定是否結束"]
    D -- 否 --> F["被強制結束：查主機重開<br/>記憶體不足、有人手動結束"]
    C -- 否 --> G{"排程時間之後<br/>有新的 start？"}
    G -- 沒有 --> H["沒啟動：crontab、cron<br/>主機重開、帳號、flock"]
    G -- 有 --> I{"最近一次是 fail？"}
    I -- 是 --> J["失敗：看錯誤內容<br/>再查錯誤信為什麼沒收到"]
    I -- 否 --> K["成功但筆數不對<br/>比對來源那段時間改了什麼"]
    E --> L["補上：最長執行時間<br/>心跳紀錄、每日狀態信"]
    F --> L
    H --> L
    J --> L
    K --> L
    style E fill:#F6D5CF,stroke:#B03A2E
    style H fill:#F6D5CF,stroke:#B03A2E
    style L fill:#DCEAE7,stroke:#2F7F78
```

## 結論

- **沒收到錯誤信，不代表排程正常。** 錯誤信寫在 catch 裡，程式沒啟動、卡住、被強制結束、查到 0 筆，都不會寄。
- **用 `flock -n` 防重複執行，就要配最長執行時間。** 不然卡住一次，之後每一次都被安靜地略過。
- **讓程式自己留下心跳。** 開始、成功（附筆數）、失敗各寫一筆，用同一個執行編號串起來。
- **用另一支程式問「上一次成功是什麼時候」。** 卡住、失敗、逾期、筆數、中斷五種狀態，第一步各不相同。
- **排程狀態每天寄，全部正常也寄。** 哪天檢查程式自己沒跑，你也會知道。

如果你的系統也有好幾支「應該每天都會跑」的排程，卻說不出它們上一次成功是什麼時候，問達工作室可以先把每支排程的現況盤點出來，再把心跳紀錄和每日檢查補上。

> 本文的兩版 `daily-export`、`job-check` 與 shell 指令都在 Ubuntu 24.04 沙盒（.NET SDK 8.0.134、runtime 8.0.34、bash 5.2.21、util-linux 2.39.3 的 flock、GNU coreutils 9.4）實際執行過，文中的輸出與實際輸出相同；寄信是寫進 `mail.log` 模擬，示範用的心跳資料（12 月 10 日到 15 日、270 筆）是用 Python 3 小程式產生的測試資料。crontab 設定、`mail` 寄信、`journalctl`／`dmesg` 查記憶體不足紀錄、外部心跳監控服務都沒有實際執行；Windows 工作排程器的兩個設定是依微軟文件的說明整理，沒有實測。
