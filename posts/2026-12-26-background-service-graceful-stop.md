---
title: 每次上新版，就有十幾位客人收到兩封出貨簡訊：背景工作要停得下來，做到一半的也要接得回去
date: 2026-12-26
category: 開發實作
summary: 一支寄出貨簡訊的 BackgroundService，每次部署後客服就接到「怎麼收到兩封」的電話；更早之前則是有一批人完全沒收到、後台一直顯示「處理中」。這篇用示範情境把部署過程實際重現，說明停止訊號送到 .NET 程式之後發生什麼事、為什麼「整批做完才存檔」加上「啟動時全部改回待處理」一定會重複寄，再改成收到停止訊號就收手、一筆一筆存進度、租約到期才重試、帶識別碼請簡訊商擋重複。程式都在沙盒以 .NET 8 實際執行過。
---

一間網路商店的出貨流程是這樣：倉庫按下「已出貨」，系統在通知表新增一筆「待寄送」，背景程式每隔幾秒把待寄送的通知拿出來，呼叫簡訊商的 API 寄給客人。

這套系統跑在容器裡，每次上新版就是 `docker stop` 舊的、啟動新的。最近客服每逢上版那天都會接到幾通電話：「我怎麼收到兩封一模一樣的出貨簡訊？」簡訊費是按封計算的，重複寄的部分也照收。

工程師回頭翻紀錄，發現這不是第一次跟部署有關的問題。三個月前出現過相反的狀況：有一批客人完全沒收到簡訊，後台那批通知一直停在「處理中」。當時的處理方式是在程式啟動時加一段「把所有處理中改回待處理」，沒收到的問題確實不見了，接著就變成現在的收到兩封。

以下的系統名稱、電話、時間都是虛構的示範情境。程式在 Ubuntu 24.04 沙盒以 .NET 8（SDK 8.0.134）實際執行；通知表用一個 JSON 檔代替，簡訊商用一個假的類別代替，`docker stop` 用一支送訊號的腳本模擬，下面會說明怎麼對應。

## 示範程式：一次拿 20 筆，整批寄完才標記

原本的背景程式繼承 `BackgroundService`，寫法很常見：

```csharp
// 原本的寫法：一次拿 20 筆，整批寄完才標記完成；停止訊號完全沒有用到
public class OldWorker(JobStore store, SmsProvider sms) : BackgroundService
{
    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        if (Environment.GetEnvironmentVariable("RESET_ON_START") == "1")
        {
            var n = store.ResetAllProcessing();          // 後來為了「卡在處理中」加的
            if (n > 0) Log.Write($"啟動時把 {n} 筆處理中改回待處理");
        }

        while (true)
        {
            var batch = store.ClaimBatch(20);
            foreach (var job in batch)
            {
                await sms.SendAsync(job, null, CancellationToken.None);
                Log.Write($"#{job.Id} 已送出");
            }
            if (batch.Count > 0)
            {
                store.MarkSent(batch);
                Log.Write($"本批 {batch.Count} 筆標記完成");
            }
            await Task.Delay(2000);
        }
    }
}
```

`ClaimBatch` 把待寄送的通知取出來、改成「處理中」並存檔；`MarkSent` 把整批改成「已寄出」再存檔。`RESET_ON_START` 是為了在同一支程式裡重現「三個月前」和「現在」兩種版本：沒設定時是最早的寫法，設成 1 就是加了啟動時改回待處理之後的寫法。

假的簡訊商把「真的發給客人」記在 `sms-provider.log`，代表簡訊商那邊的發送紀錄。每封需要 1.2 秒：0.8 秒處理，送出後還要 0.4 秒回應才傳回來。如果呼叫時帶了識別碼，同一個識別碼送過就不再發：

```csharp
// 假的簡訊商：真的「送出」時寫一行到 sms-provider.log（代表對方已經發給客人）
public class SmsProvider
{
    public const string LogPath = "sms-provider.log";

    public async Task<string> SendAsync(Job job, string? idempotencyKey, CancellationToken ct)
    {
        await Task.Delay(800, ct);                       // 對方處理中
        string result;
        if (idempotencyKey != null && File.Exists(LogPath)
            && File.ReadLines(LogPath).Any(l => l.Split(',')[2] == idempotencyKey))
            result = "duplicate";                        // 同一個識別碼已送過：不再發
        else
            result = "sent";
        File.AppendAllText(LogPath, $"{job.Id},{job.Phone},{idempotencyKey ?? "-"},{result}\n");
        await Task.Delay(400, ct);                       // 回應傳回來的時間
        return result;
    }
}
```

## 第一步：把部署過程照做一遍

`docker stop` 的做法是先送 SIGTERM，等一段時間程式還沒結束，就送 SIGKILL 強制結束。依 Docker 文件，Linux 容器預設等 10 秒（`docker stop -t` 或 compose 的 `stop_grace_period` 可以調整）。本文環境沒有 Docker，下面這支腳本照同樣的順序送訊號，結束後立刻啟動新的一份，等它把剩下的通知寄完，再對照兩邊的紀錄：

```bash
#!/bin/bash
# 模擬一次部署：啟動 → 送 SIGTERM → 超過寬限時間就 SIGKILL → 重新啟動、把剩下的做完
# 用法：MODE=old GRACE=10 ./deploy-sim.sh      （GRACE：平台等幾秒才強制結束）
#       MODE=new KILL9_AFTER=12 ./deploy-sim.sh （第 12 封送出後直接 SIGKILL，模擬當機）
cd "$(dirname "$0")"; W=./out/notify-worker; now() { date +%s%3N; }
$W seed
export T0=$(now)
$W $MODE & pid=$!
if [ -n "$KILL9_AFTER" ]; then
  until [ "$(cat sms-provider.log 2>/dev/null | wc -l)" -ge "$KILL9_AFTER" ]; do sleep 0.02; done
  sleep 0.15; kill -KILL $pid
  echo "[部署] 第 $KILL9_AFTER 封送出後 0.15 秒強制結束（模擬當機）"
else
  sleep ${TERM_AT:-5}; kill -TERM $pid; t=$(now)
  echo "[部署] 送出 SIGTERM，平台寬限 $GRACE 秒"
  for i in $(seq $((GRACE * 20))); do kill -0 $pid 2>/dev/null || break; sleep 0.05; done
  if kill -0 $pid 2>/dev/null; then kill -KILL $pid; echo "[部署] 寬限時間到，送出 SIGKILL"; fi
  echo "[部署] 舊程式在 SIGTERM 後 $(awk "BEGIN{printf \"%.1f\", ($(now)-$t)/1000}") 秒結束"
fi
exec 3>&2 2>/dev/null; wait $pid; exec 2>&3 3>&-
echo "[部署] 重新啟動"
$W $MODE & pid=$!
for i in $(seq ${MAXWAIT:-90}); do
  sleep 1; $W report | grep -q "處理中 0、待處理 0" && break
done
kill -TERM $pid; wait $pid
echo "[部署] 結果"; $W report
```

`seed` 建立 50 筆待寄送的通知並清空簡訊商紀錄，`report` 對照通知表與簡訊商紀錄。先跑「現在」的版本：

```figure caption="實際執行結果（節錄）：SIGTERM 之後照樣一封一封寄，10 秒後被強制結束；重啟時 20 筆改回待處理，其中 12 位客人收到第二封" width="760"
<div style="font-family:var(--mono);font-size:13px;line-height:1.75;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere">
<div style="color:#8FA3AD">$ MODE=old RESET_ON_START=1 GRACE=10 ./deploy-sim.sh</div>
<div>[  0.1s] 啟動（old），ShutdownTimeout = 30 秒</div>
<div>[  1.3s] #1 已送出</div>
<div style="color:#8FA3AD">　…（#2～#3 略）</div>
<div>[  4.9s] #4 已送出</div>
<div style="background:rgba(217,164,65,.22);border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;color:#fff">[  5.0s] 收到停止訊號</div>
<div>[部署] 送出 SIGTERM，平台寬限 10 秒</div>
<div>[  6.1s] #5 已送出</div>
<div style="color:#8FA3AD">　…（#6～#11 略）</div>
<div>[ 14.5s] #12 已送出</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">[部署] 寬限時間到，送出 SIGKILL</div>
<div>[部署] 舊程式在 SIGTERM 後 10.3 秒結束</div>
<div>[部署] 重新啟動</div>
<div>[ 15.4s] 啟動（old），ShutdownTimeout = 30 秒</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">[ 15.4s] 啟動時把 20 筆處理中改回待處理</div>
<div>[ 16.6s] #1 已送出</div>
<div style="color:#8FA3AD">　…</div>
<div>[ 79.6s] 本批 10 筆標記完成</div>
<div>[部署] 結果</div>
<div>通知 50 筆：已完成 50、處理中 0、待處理 0</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">簡訊商實際送出 62 封：收到 1 封 38 位、收到 2 封以上 12 位、沒收到 0 位</div>
</div>
```

通知表看起來一切正常：50 筆全部完成。簡訊商那邊卻寄了 62 封，#1 到 #12 的客人各收到兩封。

再把 `RESET_ON_START` 拿掉，跑「三個月前」的版本：

```figure caption="實際執行結果（節錄）：同樣的部署，沒有改回待處理時，20 筆永遠停在處理中；其中 7 位客人從頭到尾沒收到" width="760"
<div style="font-family:var(--mono);font-size:13px;line-height:1.75;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere">
<div style="color:#8FA3AD">$ MODE=old GRACE=10 MAXWAIT=60 ./deploy-sim.sh</div>
<div style="color:#8FA3AD">　…（SIGTERM、SIGKILL 的過程與上圖相同，程式紀錄寫到 #12）</div>
<div>[部署] 重新啟動</div>
<div>[ 15.5s] 啟動（old），ShutdownTimeout = 30 秒</div>
<div>[ 16.7s] #21 已送出</div>
<div style="color:#8FA3AD">　…</div>
<div>[ 53.6s] 本批 10 筆標記完成</div>
<div>[部署] 結果</div>
<div style="background:rgba(217,164,65,.22);border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;color:#fff">通知 50 筆：已完成 30、處理中 20、待處理 0</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">簡訊商實際送出 43 封：收到 1 封 43 位、收到 2 封以上 0 位、沒收到 7 位</div>
<div style="margin-top:10px;color:#8FA3AD">$ sed -n '11,13p' sms-provider.log</div>
<div>11,0900-000-011,-,sent</div>
<div>12,0900-000-012,-,sent</div>
<div style="background:rgba(217,164,65,.22);border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;color:#fff">13,0900-000-013,-,sent</div>
</div>
```

處理中的 20 筆裡，#1 到 #13 其實已經寄出，#14 到 #20 沒寄；從通知表完全分不出來。注意 #13：程式自己的紀錄只寫到 #12，簡訊商那邊卻送出了第 13 封。SIGKILL 剛好落在「對方已經送出、回應還沒傳回來」的那 0.4 秒。

兩個版本對照起來，問題有三層。

## 原因一：停止訊號送到了，背景程式沒在聽

.NET 的 Generic Host 收到 SIGTERM 之後，會依序做幾件事：觸發 `ApplicationStopping`、取消每個 `BackgroundService` 的 `stoppingToken`，然後等 `ExecuteAsync` 結束，最多等 `HostOptions.ShutdownTimeout`。上面的輸出第一行把這個值印出來了：.NET 8 沒有特別設定時是 30 秒。

```mermaid caption="docker stop 時的順序：程式要等 30 秒，平台只給 10 秒；背景程式沒檢查 stoppingToken，一直寄到被強制結束"
sequenceDiagram
    participant P as 平台（docker stop）
    participant H as .NET Host
    participant W as 背景程式
    P->>H: SIGTERM
    H->>W: 取消 stoppingToken
    Note over W: while (true) 沒檢查<br/>Task.Delay 沒帶 token<br/>照樣寄下一封
    Note over H: 最多等 ShutdownTimeout（30 秒）
    P->>H: 10 秒到，SIGKILL
    Note over W: 已寄出 12～13 封<br/>整批都還是「處理中」
```

舊程式有三個地方都沒用到 `stoppingToken`：迴圈條件是 `while (true)`、寄送傳的是 `CancellationToken.None`、等待用的是 `Task.Delay(2000)`。取消訊號送到了，沒有任何一行程式在看它。

如果平台願意等久一點呢？把腳本的寬限改成 90 秒再跑一次（`GRACE=90`），舊程式在 SIGTERM 之後又寄了 30 秒：先把第一批做完、標記完成，等了 2 秒，又拿了新的一批，寄到第 7 封時 30 秒到了，Host 不再等待、程式直接結束，結果是 7 位客人收到兩封。平台給的時間比較長，只是讓重複的數量變少，問題還在。

## 原因二：進度留在記憶體裡，整批做完才存

舊程式的進度只有兩個存檔點：拿到一批時（全部改成處理中）、整批寄完時（全部改成已寄出）。中間不管寄了幾封，通知表都看不出來。只要程式在一批的中間結束，不管是部署、主機重開機還是記憶體不足被系統砍掉，這一批的狀態都是錯的。

## 原因三：「啟動時全部改回待處理」把兩種情況混在一起

處理中的 20 筆，其實是兩種情況：已經寄出但還沒標記的，和根本還沒寄的。最早的版本兩種都不處理，所以沒寄的客人永遠收不到；後來的修法兩種都重寄，所以已寄的客人收到兩封。

只靠自己的通知表，分不出這兩種，而且就算每寄一封就存一次，也一定還有一段空窗：#13 那 0.4 秒就是例子，對方已經送出，自己還沒收到回應。要把這段空窗補起來，得請對方幫忙判斷重複。

## 修正：收手、逐筆存進度、租約到期才重試、帶識別碼

修正後的背景程式：

```csharp
// 修正後：一次處理一筆、每筆完成就存檔；收到停止訊號後不再拿新工作，手上這筆做完才結束
public class NewWorker(JobStore store, SmsProvider sms) : BackgroundService
{
    static readonly TimeSpan SendTimeout = TimeSpan.FromSeconds(5);   // 單筆上限，要比 ShutdownTimeout 短
    static readonly TimeSpan Lease = TimeSpan.FromSeconds(10);        // 處理中超過這個時間，視為上一個程式已中斷
    readonly bool _useKey = Environment.GetEnvironmentVariable("IDEMPOTENCY") != "0";

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        while (!stoppingToken.IsCancellationRequested)
        {
            foreach (var j in store.RequeueExpired(Lease))
                Log.Write($"#{j.Id} 處理中超過 {Lease.TotalSeconds} 秒，改回待處理（將是第 {j.Attempts + 1} 次）");

            var job = store.ClaimBatch(1).FirstOrDefault();
            if (job is null)
            {
                try { await Task.Delay(2000, stoppingToken); }
                catch (OperationCanceledException) { break; }
                continue;
            }

            // 手上這筆不跟著停止訊號取消：寄到一半中斷，反而不知道對方到底送出了沒有
            using var timeout = Environment.GetEnvironmentVariable("LINK_STOP") == "1"
                ? CancellationTokenSource.CreateLinkedTokenSource(stoppingToken)   // 對照組：跟著停止訊號取消
                : new CancellationTokenSource();
            timeout.CancelAfter(SendTimeout);
            try
            {
                var key = _useKey ? $"ship-notice-{job.Id}" : null;
                var result = await sms.SendAsync(job, key, timeout.Token);
                store.MarkSent([job]);
                Log.Write(result == "sent" ? $"#{job.Id} 已送出" : $"#{job.Id} 簡訊商回覆已送過，直接標記完成");
            }
            catch (OperationCanceledException)
            {
                // 逾時（或對照組被停止訊號取消）：不確定對方有沒有送出，保持處理中，租約到期後用同一個識別碼重送
                Log.Write($"#{job.Id} 沒等到簡訊商回應，保留處理中等待重試");
            }
        }
        Log.Write($"已停止：待處理 {store.Count("pending")} 筆、處理中 {store.Count("processing")} 筆");
    }
}
```

`IDEMPOTENCY` 和 `LINK_STOP` 兩個環境變數只是為了下面的對照實驗，正式程式不需要。另外在 `Program.cs` 把停止時的等待時間縮短：

```csharp
// 停止時最多等 8 秒：要比平台強制結束的時間（docker stop 預設 10 秒）短
builder.Services.Configure<HostOptions>(o => o.ShutdownTimeout = TimeSpan.FromSeconds(8));
```

改了五件事：

1. **`stoppingToken` 用在「要不要拿下一筆」和「閒置等待」。** 迴圈條件檢查它，`Task.Delay` 帶著它。收到停止訊號後不再拿新工作，閒置中的等待也會立刻結束。
2. **手上這筆用自己的逾時，不跟著停止訊號取消。** 寄送有 5 秒上限，但不因為部署就中途放棄。理由在下一節的對照實驗。
3. **一筆一筆存進度。** 拿一筆、改處理中、寄、改已寄出，每一步都存檔。中斷時最多只有一筆的狀態不確定。
4. **處理中超過租約時間（10 秒）才改回待處理，並保留嘗試次數。** 租約要比單筆逾時（5 秒）長，才不會把「還在寄、只是比較慢」的那筆誤判成中斷。這支示範程式只跑一份；如果同時跑好幾份，「拿一筆並改成處理中」要用資料庫的條件式更新，避免兩份拿到同一筆，做法可以參考[兩個人同時買最後一件的那篇](https://hn83320589.github.io/wenda-studio/blog/prevent-overselling/)。
5. **寄送時帶識別碼。** 同一則通知不管重試幾次，都用同一個識別碼（`ship-notice-12`），由簡訊商判斷是不是送過。這和[結帳的冪等鍵](https://hn83320589.github.io/wenda-studio/blog/idempotency-key-double-submit/)是同一個想法。前提是簡訊商的 API 有提供這類功能，要先查對方的文件；沒有的話，只能把空窗縮到最小，並在重試的那筆記下來讓人確認。

ShutdownTimeout 設成 8 秒，比平台的 10 秒短，而單筆逾時 5 秒又比 8 秒短：手上這筆最慢 5 秒內一定結束，程式在平台動手之前就能自己收尾。如果某些工作一筆就要很久，方向相反：把平台的寬限時間調長（`docker stop -t`、compose 的 `stop_grace_period`），再讓 ShutdownTimeout 跟著調整。

## 結果：部署 1.2 秒結束，當機也只寄一次

同一支腳本換成修正後的版本，分別跑「正常部署」和「第 12 封送出後 0.15 秒直接 SIGKILL（模擬當機）」：

```figure caption="實際執行結果（節錄）：左邊是正常部署，收到停止訊號後把 #5 寄完就結束；右邊是當機，#12 租約到期後重送，簡訊商以識別碼判斷已送過" width="820"
<div style="display:flex;flex-wrap:wrap;gap:12px;font-family:var(--mono);font-size:12.5px;line-height:1.7">
<div style="flex:1 1 360px;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:16px 18px;overflow-wrap:anywhere">
<div style="color:#8FA3AD">$ MODE=new GRACE=10 ./deploy-sim.sh</div>
<div>[  0.1s] 啟動（new），ShutdownTimeout = 8 秒</div>
<div>[  4.9s] #4 已送出</div>
<div style="background:rgba(217,164,65,.22);border-left:3px solid #D9A441;margin:0 -10px;padding:0 7px;color:#fff">[  5.0s] 收到停止訊號</div>
<div>[  6.1s] #5 已送出</div>
<div>[  6.1s] 已停止：待處理 45 筆、處理中 0 筆</div>
<div>[  6.1s] 程式結束</div>
<div style="background:rgba(63,138,92,.35);border-left:3px solid #5DB07D;margin:0 -10px;padding:0 7px;color:#fff">[部署] 舊程式在 SIGTERM 後 1.2 秒結束</div>
<div>[  6.3s] 啟動（new），ShutdownTimeout = 8 秒</div>
<div>[  7.5s] #6 已送出</div>
<div style="color:#8FA3AD">　…</div>
<div>通知 50 筆：已完成 50、處理中 0、待處理 0</div>
<div style="background:rgba(63,138,92,.35);border-left:3px solid #5DB07D;margin:0 -10px;padding:0 7px;color:#fff">簡訊商實際送出 50 封：收到 1 封 50 位、收到 2 封以上 0 位、沒收到 0 位</div>
</div>
<div style="flex:1 1 360px;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:16px 18px;overflow-wrap:anywhere">
<div style="color:#8FA3AD">$ MODE=new KILL9_AFTER=12 ./deploy-sim.sh</div>
<div>[ 13.4s] #11 已送出</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -10px;padding:0 7px;color:#fff">[部署] 第 12 封送出後 0.15 秒強制結束（模擬當機）</div>
<div>[ 14.4s] 啟動（new），ShutdownTimeout = 8 秒</div>
<div>[ 15.6s] #13 已送出</div>
<div style="color:#8FA3AD">　…（#14～#20 略）</div>
<div style="background:rgba(217,164,65,.22);border-left:3px solid #D9A441;margin:0 -10px;padding:0 7px;color:#fff">[ 24.1s] #12 處理中超過 10 秒，改回待處理（將是第 2 次）</div>
<div style="background:rgba(63,138,92,.35);border-left:3px solid #5DB07D;margin:0 -10px;padding:0 7px;color:#fff">[ 25.3s] #12 簡訊商回覆已送過，直接標記完成</div>
<div style="color:#8FA3AD">　…</div>
<div>通知 50 筆：已完成 50、處理中 0、待處理 0</div>
<div style="background:rgba(63,138,92,.35);border-left:3px solid #5DB07D;margin:0 -10px;padding:0 7px;color:#fff">簡訊商實際送出 50 封：收到 1 封 50 位、收到 2 封以上 0 位、沒收到 0 位；同一識別碼被擋下 1 次</div>
</div>
</div>
```

當機那一次，#12 在簡訊商那邊已經送出，通知表還是處理中。重啟後程式先處理其他通知，#12 等租約到期才重送，帶的是同一個識別碼，簡訊商回覆送過了，客人只收到一封。順序因此和原本不同（#13 比 #12 先寄），如果業務上要求嚴格照順序，要另外設計。

## 對照：手上這筆要不要跟著停止訊號取消

直覺的修法是「把 `stoppingToken` 傳到每一個地方」，包括寄送本身。把 `LINK_STOP=1` 打開（寄送的逾時連結 `stoppingToken`），拿掉識別碼，SIGTERM 安排在第 5 封送出後、回應傳回前（`TERM_AT=5.9`）：

- 程式在 SIGTERM 後 0.1 秒就結束，看起來更快。
- 但 #5 被取消時，簡訊商其實已經送出了。通知表留下一筆處理中，租約到期後重送，#5 的客人收到兩封（簡訊商共送出 51 封）。

中途取消只是把「做到一半」從程式裡搬到對方那邊。比較穩的做法是停止訊號只用來「不再拿新的」，手上這筆交給自己的逾時決定。

把幾次實際執行的結果排在一起：

```figure caption="七次實際執行的結果：同一份 50 筆通知、同一支模擬部署腳本" width="820"
<div style="font-family:var(--sans);font-size:14px;color:#1B2B3A;background:#F7F5F0;border-radius:10px;padding:18px 20px">
<table style="width:100%;border-collapse:collapse;line-height:1.5">
<thead><tr style="border-bottom:2px solid #1B2B3A;text-align:left">
<th style="padding:6px 8px">寫法</th><th style="padding:6px 8px">怎麼結束</th><th style="padding:6px 8px;text-align:right;white-space:nowrap">送出封數</th><th style="padding:6px 8px;text-align:right;white-space:nowrap">收到 2 封</th><th style="padding:6px 8px;text-align:right;white-space:nowrap">沒收到</th></tr></thead>
<tbody>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:6px 8px">原本（三個月前）</td><td style="padding:6px 8px">寬限 10 秒，SIGKILL</td><td style="padding:6px 8px;text-align:right">43</td><td style="padding:6px 8px;text-align:right">0</td><td style="padding:6px 8px;text-align:right;color:#B03A2E;font-weight:700">7＊</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:6px 8px">原本＋啟動時全部改回</td><td style="padding:6px 8px">寬限 10 秒，SIGKILL</td><td style="padding:6px 8px;text-align:right">62</td><td style="padding:6px 8px;text-align:right;color:#B03A2E;font-weight:700">12</td><td style="padding:6px 8px;text-align:right">0</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:6px 8px">原本＋啟動時全部改回</td><td style="padding:6px 8px">寬限 90 秒，30.1 秒後自行結束</td><td style="padding:6px 8px;text-align:right">57</td><td style="padding:6px 8px;text-align:right;color:#B03A2E;font-weight:700">7</td><td style="padding:6px 8px;text-align:right">0</td></tr>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(63,138,92,.10)"><td style="padding:6px 8px">修正後</td><td style="padding:6px 8px">寬限 10 秒，1.2 秒後自行結束</td><td style="padding:6px 8px;text-align:right">50</td><td style="padding:6px 8px;text-align:right">0</td><td style="padding:6px 8px;text-align:right">0</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:6px 8px">修正後，但寄送跟著停止訊號取消、無識別碼</td><td style="padding:6px 8px">寬限 10 秒，0.1 秒後自行結束</td><td style="padding:6px 8px;text-align:right">51</td><td style="padding:6px 8px;text-align:right;color:#B03A2E;font-weight:700">1</td><td style="padding:6px 8px;text-align:right">0</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:6px 8px">修正後，無識別碼</td><td style="padding:6px 8px">當機（SIGKILL）</td><td style="padding:6px 8px;text-align:right">51</td><td style="padding:6px 8px;text-align:right;color:#B03A2E;font-weight:700">1</td><td style="padding:6px 8px;text-align:right">0</td></tr>
<tr style="background:rgba(63,138,92,.10)"><td style="padding:6px 8px">修正後＋識別碼</td><td style="padding:6px 8px">當機（SIGKILL）</td><td style="padding:6px 8px;text-align:right">50</td><td style="padding:6px 8px;text-align:right">0</td><td style="padding:6px 8px;text-align:right">0</td></tr>
</tbody></table>
<div style="margin-top:10px;font-size:13px;color:#5B6770">「送出封數」是簡訊商實際發出的封數；「收到 2 封」與「沒收到」的單位是人數，每位客人應該剛好收到 1 封。＊另有 20 筆永遠停在處理中。</div>
</div>
```

正常部署時，前四項修正就夠了；識別碼負責的是部署以外的中斷：當機、記憶體不足、主機重開機。這些情況不會先送 SIGTERM，程式再怎麼寫都收不了尾。

## 修正後的流程

```mermaid caption="修正後每一筆通知的處理順序：停止訊號只決定「要不要拿下一筆」"
flowchart TD
    A{"收到停止訊號？"} -->|"是"| Z["記錄剩幾筆，結束"]
    A -->|"否"| B["處理中超過租約的<br/>改回待處理"]
    B --> C{"有待處理的嗎？"}
    C -->|"沒有"| D["等 2 秒<br/>（停止訊號可中斷）"] --> A
    C -->|"有"| E["拿一筆，改成處理中<br/>存檔"]
    E --> F["用同一個識別碼寄送<br/>單筆逾時 5 秒"]
    F -->|"成功或對方回覆已送過"| G["改成已寄出，存檔"] --> A
    F -->|"逾時"| H["保留處理中<br/>等租約到期重試"] --> A
```

## 容器裡還要確認的一件事

上面的修正有一個前提：SIGTERM 真的送得到 .NET 程式。Docker 文件提到，Dockerfile 的 `CMD`、`ENTRYPOINT` 如果用字串形式（`CMD dotnet App.dll`），程式會由 shell 啟動，訊號可能送不到程式本身，結果就是每次都等滿寬限時間被 SIGKILL；要改用 JSON 陣列形式（`CMD ["dotnet", "App.dll"]`）。本文環境沒有 Docker，這一點沒有實際驗證。最簡單的確認方式是看部署紀錄：如果 `docker stop` 每次都剛好花 10 秒，訊號多半沒送到，或程式沒在聽。

## 學到什麼

- **部署後才出現的重複或遺漏，先看停止時發生什麼事。** 把「送 SIGTERM、等幾秒、SIGKILL、重啟」照做一遍，再拿自己的紀錄和對方的紀錄對照。
- **`stoppingToken` 要有人看。** `while (true)`、沒帶 token 的 `Task.Delay`，會讓程式等到被強制結束。
- **停止訊號用來「不再拿新的」，手上這筆交給自己的逾時。** 中途取消外部呼叫，只會讓「對方到底做了沒」變成未知。
- **三個時間要排好：單筆逾時 < ShutdownTimeout < 平台寬限。** .NET 8 的 ShutdownTimeout 預設 30 秒，Docker 預設 10 秒，兩個預設值放在一起就是反的。
- **進度一筆一筆存，處理中要有租約。** 「啟動時全部改回待處理」分不出已寄和未寄。
- **最後那段空窗要靠對方擋。** 對外的呼叫帶固定的識別碼，先確認對方的 API 支不支援。

如果你的系統也有一到部署、重開機就重複寄信、重複扣款，或有資料永遠停在「處理中」的狀況，問達工作室可以先把停止和重啟的過程重現出來，對照兩邊的紀錄找出是哪一段空窗，再把背景程式改成停得下來、接得回去。

> 本文的示範程式與七次模擬部署都在 Ubuntu 24.04 沙盒（.NET SDK 8.0.134）實際執行過，文中的程式碼與執行時相同，輸出為實際輸出的節錄，數字未更動；「…略」與部署腳本中 bash 的 Killed 訊息為整理時刪去。通知表以 JSON 檔代替資料表，簡訊商是假的類別（固定 1.2 秒），`docker stop` 由腳本送 SIGTERM／SIGKILL 模擬，當機以 SIGKILL 模擬；每次執行的時間點會有些微差異，例如「原本＋啟動時全部改回」另一次執行是 13 位收到兩封。Docker 的預設寬限 10 秒與 `CMD` 寫法的說明取自 Docker 官方文件，沒有在本文環境執行；同時執行多份背景程式時的條件式更新也沒有在本文執行。
