---
title: 後台存檔轉了 50 秒跳出 Lock wait timeout，重開網站也沒用：擋住大家的，是一個沒按 Commit 的管理工具視窗
date: 2026-12-29
category: 資料庫
summary: 某天下午，網路商店後台改訂單狀態全部轉圈 50 秒後失敗，連新增訂單也不行，重開網站沒用，一個多小時後又自己好了。這篇用示範情境重現：有人用資料庫管理工具改了一位客人的備註，工具設成手動提交，沒按 Commit 就離開；那個欄位沒有索引，改 1 列卻鎖住整張表。文中說明怎麼用三個查詢找出擋路的交易、KILL 之前要先知道什麼、為什麼加索引能縮小影響，以及縮短等待、監控長交易與自動中斷閒置交易三種預防做法。PHP 與 SQL 都在 MariaDB 實際執行過。
---

一家網路商店的後台，某天下午客服反映：改訂單狀態時按下存檔，畫面轉了快一分鐘，然後跳出「系統錯誤」。換一張訂單也一樣，連新增訂單都失敗；查詢訂單倒是正常。工程師翻 log，每一筆都是同一句：

```text
SQLSTATE[HY000]: General error: 1205 Lock wait timeout exceeded; try restarting transaction
```

那天沒有人上版。重開 PHP、重開網站，沒有用。一個多小時後，所有功能又突然恢復正常，好像什麼事都沒發生過。

以下的系統名稱、帳號、單號與時間都是虛構的示範情境。文中的 PHP 與 SQL 在 Ubuntu 24.04 沙盒以 PHP 8.3.6、MariaDB 10.11.14 實際執行，輸出與文中相同；輸出裡的時間是沙盒執行當下的時間。

## 1205 在說什麼

1205 的意思是：這句 SQL 要改的那一列，已經被另一個還沒結束的交易鎖住，等了 `innodb_lock_wait_timeout` 秒（MariaDB／MySQL 預設 50 秒）還等不到，只好放棄。

所以存檔那句 SQL 本身沒有錯，它只是在排隊。這也解釋了為什麼重開網站沒用：擋在前面的那個交易，根本不是網站開的。

## 重現：一位客人的備註

示範的訂單表有 2,000 筆，客人電話欄位 `customer_phone` 沒有索引：

```sql
CREATE TABLE orders (
  id INT AUTO_INCREMENT PRIMARY KEY,
  order_no VARCHAR(20) NOT NULL,
  customer_phone VARCHAR(20) NOT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'paid',
  note VARCHAR(200) NOT NULL DEFAULT '',
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;
-- 2,000 筆示範訂單由 MariaDB 的 seq_1_to_2000 產生，其中一筆的電話是 0912345678
```

那天下午，有人接到客人來電要改收件地址，用資料庫管理工具連上正式資料庫，下了一句 UPDATE。工具設成「手動提交」，改完沒有按 Commit，視窗開著就去開會了。下面用一支 PHP 模擬這個視窗：

```php
<?php
// 模擬「資料庫管理工具，自動提交關閉」：改一筆資料後沒有按 Commit，人就離開了
require 'db.php';
$pdo = db('shop_admin');
$pdo->exec('SET autocommit = 0');                 // 工具設成手動提交
$n = $pdo->exec("UPDATE orders SET note = '客人改收件地址' WHERE customer_phone = '0912345678'");
echo now(), " 管理工具：UPDATE 完成，影響 {$n} 筆，還沒 commit\n";
sleep((int)($argv[1] ?? 600));                    // 視窗開著，連線一直在
try { $pdo->exec('COMMIT'); echo now(), " 管理工具：回來按下 Commit，成功\n"; }
catch (PDOException $e) { echo now(), " 管理工具：回來按下 Commit，失敗：", $e->getMessage(), "\n"; }
```

後台的存檔只是一句很普通的 UPDATE：

```php
<?php
// 後台「更新訂單狀態」的存檔（節錄）
require 'db.php';
$id = (int)$argv[1];
$pdo = db('shop_web');
$t = microtime(true);
try {
    $st = $pdo->prepare("UPDATE orders SET status = 'shipped', updated_at = NOW() WHERE id = ?");
    $st->execute([$id]);
    printf("%s 存檔 #%d 成功，花了 %.1f 秒\n", now(), $id, microtime(true) - $t);
} catch (PDOException $e) {
    printf("%s 存檔 #%d 失敗，等了 %.1f 秒：%s\n", now(), $id, microtime(true) - $t, $e->getMessage());
}
```

`db.php` 只是建立 PDO 連線（`ERRMODE_EXCEPTION`）和印出時間的小函式，這裡省略。先讓「管理工具」改完不提交、70 秒後才回來按 Commit，中間存檔 #42、存檔 #1500，再查詢一張、新增一張訂單（這支的等待上限設成 5 秒，只為了快點看到結果）：

```figure caption="實際執行結果：被改的是 #1873，存檔 #42 卻等滿 50 秒失敗；查詢正常、新增訂單也被擋；管理工具一提交，等在後面的 #1500 就成功了" width="760"
<div style="font-family:var(--mono);font-size:13px;line-height:1.8;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere">
<div style="background:rgba(217,164,65,.22);border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;color:#fff">09:08:52 管理工具：UPDATE 完成，影響 1 筆，還沒 commit</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">09:09:44 存檔 #42 失敗，等了 50.0 秒：SQLSTATE[HY000]: General error: 1205 Lock wait timeout exceeded; try restarting transaction</div>
<div>09:09:44 查詢 #42：成功（paid），0.00 秒</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">09:09:49 新增訂單：失敗，等了 5.0 秒，錯誤碼 1205</div>
<div style="background:rgba(217,164,65,.22);border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;color:#fff">09:10:02 管理工具：回來按下 Commit，成功</div>
<div style="background:rgba(63,138,92,.35);border-left:3px solid #6FBF8A;margin:0 -12px;padding:0 9px;color:#fff">09:10:02 存檔 #1500 成功，花了 18.0 秒</div>
</div>
```

三個現象都對上了：改的是 #1873，#42 和 #1500 卻一起被擋；查詢不受影響；那個人一回來提交，所有東西就恢復。「一個多小時後突然好了」，就是他開完會回到座位的時間。

## 用三個查詢找出擋路的交易

正在卡的時候，用有 `PROCESS` 權限的帳號連上資料庫，依序跑三個查詢：

```sql
-- 1. 目前每個連線在做什麼
SELECT id, user, host, command, time, state, LEFT(info, 60) AS info
FROM information_schema.PROCESSLIST
WHERE db = 'shop' ORDER BY time DESC;

-- 2. 還沒結束的交易：開了多久、鎖了幾列、改了幾列
SELECT t.trx_mysql_thread_id AS thread, t.trx_state AS state,
       TIMESTAMPDIFF(SECOND, t.trx_started, NOW()) AS age_s,
       t.trx_rows_locked AS rows_locked, t.trx_rows_modified AS rows_modified,
       LEFT(IFNULL(t.trx_query, '(閒置，沒有在執行)'), 40) AS current_sql
FROM information_schema.INNODB_TRX t ORDER BY t.trx_started;

-- 3. 誰在等誰
SELECT r.trx_mysql_thread_id AS waiting_thread,
       TIMESTAMPDIFF(SECOND, r.trx_wait_started, NOW()) AS wait_s,
       LEFT(r.trx_query, 50) AS waiting_sql,
       b.trx_mysql_thread_id AS blocking_thread
FROM information_schema.INNODB_LOCK_WAITS w
JOIN information_schema.INNODB_TRX r ON r.trx_id = w.requesting_trx_id
JOIN information_schema.INNODB_TRX b ON b.trx_id = w.blocking_trx_id;
```

```figure caption="實際執行結果（重新執行一次，存檔 #42 等到第 12 秒時查詢）：連線 22 閒置中，卻有一個開了 20 秒、鎖住 2008 列、只改了 1 列的交易；連線 23 正在等它" width="760"
<div style="font-family:var(--sans);font-size:14px;color:#1B2B3A;background:#F7F5F0;border-radius:10px;padding:18px 20px">
<div style="font-weight:700;margin-bottom:6px">1. PROCESSLIST</div>
<table style="width:100%;border-collapse:collapse;line-height:1.5;font-family:var(--mono);font-size:13px;margin-bottom:14px">
<thead><tr style="border-bottom:2px solid #1B2B3A;text-align:left"><th style="padding:4px 6px">id</th><th style="padding:4px 6px">user</th><th style="padding:4px 6px">command</th><th style="padding:4px 6px">time</th><th style="padding:4px 6px">state</th><th style="padding:4px 6px">info</th></tr></thead>
<tbody>
<tr style="background:rgba(217,164,65,.22)"><td style="padding:4px 6px;font-weight:700">22</td><td style="padding:4px 6px">shop_admin</td><td style="padding:4px 6px">Sleep</td><td style="padding:4px 6px">19</td><td style="padding:4px 6px"></td><td style="padding:4px 6px">NULL</td></tr>
<tr><td style="padding:4px 6px">23</td><td style="padding:4px 6px">shop_web</td><td style="padding:4px 6px">Query</td><td style="padding:4px 6px">11</td><td style="padding:4px 6px">Updating</td><td style="padding:4px 6px">UPDATE orders SET status = 'shipped', …</td></tr>
</tbody></table>
<div style="font-weight:700;margin-bottom:6px">2. INNODB_TRX</div>
<table style="width:100%;border-collapse:collapse;line-height:1.5;font-family:var(--mono);font-size:13px;margin-bottom:14px">
<thead><tr style="border-bottom:2px solid #1B2B3A;text-align:left"><th style="padding:4px 6px">thread</th><th style="padding:4px 6px">state</th><th style="padding:4px 6px">age_s</th><th style="padding:4px 6px">rows_locked</th><th style="padding:4px 6px">rows_modified</th><th style="padding:4px 6px">current_sql</th></tr></thead>
<tbody>
<tr style="background:rgba(217,164,65,.22)"><td style="padding:4px 6px;font-weight:700">22</td><td style="padding:4px 6px">RUNNING</td><td style="padding:4px 6px">20</td><td style="padding:4px 6px;color:#B03A2E;font-weight:700">2008</td><td style="padding:4px 6px">1</td><td style="padding:4px 6px">(閒置，沒有在執行)</td></tr>
<tr><td style="padding:4px 6px">23</td><td style="padding:4px 6px">LOCK WAIT</td><td style="padding:4px 6px">12</td><td style="padding:4px 6px">1</td><td style="padding:4px 6px">0</td><td style="padding:4px 6px">UPDATE orders SET status = 'shipped', up</td></tr>
</tbody></table>
<div style="font-weight:700;margin-bottom:6px">3. 誰在等誰</div>
<table style="width:100%;border-collapse:collapse;line-height:1.5;font-family:var(--mono);font-size:13px">
<thead><tr style="border-bottom:2px solid #1B2B3A;text-align:left"><th style="padding:4px 6px">waiting_thread</th><th style="padding:4px 6px">wait_s</th><th style="padding:4px 6px">waiting_sql</th><th style="padding:4px 6px">blocking_thread</th></tr></thead>
<tbody>
<tr><td style="padding:4px 6px">23</td><td style="padding:4px 6px">12</td><td style="padding:4px 6px">UPDATE orders SET status = 'shipped', updated_at =</td><td style="padding:4px 6px;color:#B03A2E;font-weight:700">22</td></tr>
</tbody></table>
<div style="margin-top:10px;font-size:13px;color:#5B6770">host 欄位在沙盒裡兩個連線都是 localhost 加連接埠，正式環境會是發出連線那台電腦的 IP，這裡省略。</div>
</div>
```

重點在第 1 和第 2 張表要一起看：連線 22 的 `command` 是 `Sleep`，在 PROCESSLIST 裡看起來什麼都沒做，很容易被略過；但 INNODB_TRX 顯示它有一個還沒結束的交易，`current_sql` 是空的。**閒置、可是交易開著**，就是「改完沒按 Commit」或「程式開了交易卻沒走到 commit」的樣子。

`user` 是 `shop_admin`，網站用的帳號是 `shop_web`，所以可以先確定不是網站程式，而是有人拿管理帳號連進來。如果大家共用同一個管理帳號，查到這裡就只剩 IP 能追了，這也是後面建議改成個人帳號的原因。

第 3 個查詢在 MariaDB 可以用。MySQL 8.0 已經移除 `INNODB_LOCK_WAITS`，要改查 `sys.innodb_lock_waits`（或 `performance_schema.data_lock_waits`），本文沒有在 MySQL 上執行這部分。

```mermaid caption="管理工具的交易從 UPDATE 開始就鎖住整張表，直到提交、rollback 或連線中斷才放開；這段時間網站的存檔和新增都在排隊，等滿 50 秒就回 1205"
sequenceDiagram
    participant G as 管理工具（shop_admin）
    participant D as 資料庫
    participant W as 後台存檔（shop_web）
    G->>D: SET autocommit = 0
    G->>D: UPDATE … WHERE customer_phone = '0912345678'
    Note over D: 沒有索引，整張表掃過一遍<br/>掃過的 2,000 列都上鎖
    Note over G: 沒按 Commit，人離開
    W->>D: UPDATE … WHERE id = 42
    Note over D: 訂單 42 被鎖住，排隊
    D-->>W: 50 秒到，1205
    W->>D: INSERT 新訂單
    Note over D: 表尾的間隙也被鎖住，排隊
    G->>D: COMMIT（或 KILL、斷線時 rollback）
    Note over D: 鎖放開，排隊的依序完成
```

## 為什麼改 1 列，卻鎖住 2,000 列

`rows_locked` 是 2008（這個數字是估計值，會比實際列數略多），表裡只有 2,000 筆。原因在 `WHERE customer_phone = '0912345678'`：這個欄位沒有索引，InnoDB 只能把整張表掃過一遍，在預設的 REPEATABLE READ 隔離等級下，掃過的每一列都會上鎖，而且一直鎖到交易結束。連表尾的「間隙」也鎖了，所以新增訂單一樣被擋。

同樣的情境，換兩種條件各跑一次，存檔 #42（不相干的訂單）和 #1873（被改的那筆）：

```figure caption="實際執行結果：沒有索引時改 1 列鎖住 2008 列，連不相干的 #42 都存不了；加上索引後只鎖 3 列，#42 立刻成功，被改的 #1873 仍然要等" width="600"
<div style="font-family:var(--sans);font-size:14px;color:#1B2B3A;background:#F7F5F0;border-radius:10px;padding:18px 20px">
<table style="width:100%;border-collapse:collapse;line-height:1.5">
<thead><tr style="border-bottom:2px solid #1B2B3A;text-align:left"><th style="padding:6px 8px">條件</th><th style="padding:6px 8px">鎖住</th><th style="padding:6px 8px">存檔 #42</th><th style="padding:6px 8px">存檔 #1873</th></tr></thead>
<tbody>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:6px 8px">沒有索引<br><span style="font-size:12px;color:#5B6770">REPEATABLE READ（預設）</span></td><td style="padding:6px 8px;color:#B03A2E;font-weight:700">2008 列</td><td style="padding:6px 8px;color:#B03A2E">等 5.0 秒，1205</td><td style="padding:6px 8px;color:#B03A2E">等 5.0 秒，1205</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:6px 8px">沒有索引<br><span style="font-size:12px;color:#5B6770">READ COMMITTED</span></td><td style="padding:6px 8px">1 列</td><td style="padding:6px 8px;color:#3F8A5C">成功，0.00 秒</td><td style="padding:6px 8px;color:#B03A2E">等 5.0 秒，1205</td></tr>
<tr><td style="padding:6px 8px">customer_phone 加上索引<br><span style="font-size:12px;color:#5B6770">REPEATABLE READ（預設）</span></td><td style="padding:6px 8px">3 列</td><td style="padding:6px 8px;color:#3F8A5C">成功，0.00 秒</td><td style="padding:6px 8px;color:#B03A2E">等 5.0 秒，1205</td></tr>
</tbody></table>
<div style="margin-top:10px;font-size:13px;color:#5B6770">每一列都是重建資料表後各跑一次；為了快點看到結果，存檔的等待上限設成 5 秒。「改了」的列數三種都是 1。</div>
</div>
```

三點要分清楚：

- **加索引不會讓交易「不擋人」，只是讓它只擋該擋的。** #1873 正在被人修改，另一個人要改同一筆就該等，這是鎖在保護資料。
- **READ COMMITTED 也能讓 #42 通過**，但隔離等級會影響整個系統裡所有交易讀到的資料，不適合為了這件事臨時切換。真的要換，是另一個要先評估、測試的決定。
- 人工改正式資料時，**先用條件查出主鍵，再用 `WHERE id = ?` 改**。這樣就算忘了提交，鎖住的也只有那幾列。

## 止血：KILL 之前先知道兩件事

找到擋路的連線後，最快的止血方式是 `KILL 連線編號`。被中斷的連線，交易會 rollback，鎖跟著放開：

```text
09:11:16 管理工具：UPDATE 完成，影響 1 筆，還沒 commit
09:11:23 KILL 26
09:11:23 存檔 #42 成功，花了 5.0 秒
+------+---------+------+
| id   | status  | note |
+------+---------+------+
|   42 | shipped |      |
| 1873 | paid    |      |
+------+---------+------+
09:11:36 管理工具：回來按下 Commit，失敗：SQLSTATE[HY000]: General error: 2006 MySQL server has gone away
```

（重新執行一次，所以連線編號是 26。）KILL 之後等在後面的 #42 立刻成功，但 #1873 的備註是空的：那位同事改的收件地址也一起被 rollback 了。他回來按 Commit 只會看到連線已經斷掉。

所以 KILL 之前要先知道：

1. **這個交易改了什麼。** `rows_modified` 是 1，影響不大；如果是幾萬列，rollback 本身也要花時間，而且要確定這些修改丟掉沒關係。
2. **改的人是誰、要不要重做。** 先找到人，請他重新改一次並立刻提交；找不到人，KILL 之後也要通知他，不然客人的地址就這樣默默沒改到。

## 預防：讓同樣的事不再卡一個小時

### 1. 網站不要陪著等 50 秒

使用者盯著轉圈 50 秒，最後只看到「系統錯誤」，通常會再按一次，又多一個在排隊的請求。後台的存檔可以把等待上限縮短，等不到就直接告訴使用者：

```php
<?php
// 修改後的存檔：最多等 5 秒，等不到就告訴使用者，並記一筆紀錄
require 'db.php';
$id = (int)$argv[1];
$pdo = db('shop_web');
$pdo->exec('SET SESSION innodb_lock_wait_timeout = 5');
try {
    $pdo->prepare("UPDATE orders SET status = 'shipped', updated_at = NOW() WHERE id = ?")->execute([$id]);
    echo now(), " 存檔 #{$id} 成功\n";
} catch (PDOException $e) {
    if (($e->errorInfo[1] ?? 0) !== 1205) throw $e;
    error_log(now() . " lock wait timeout: order={$id}");   // 對照監控紀錄，就知道當時在等誰
    echo now(), " 畫面顯示：這張訂單有人正在修改，請稍後再存一次（#{$id}）\n";
}
```

5 秒是示範值，要依系統裡正常操作最久會等多久來定。這段只處理 1205，其他錯誤照樣往外丟。

### 2. 每分鐘找一次「開太久」的交易

用排程每分鐘跑一支檢查程式，把開了超過 N 秒的交易列出來，有就以結束代碼 1 結束，讓排程通知人：

```php
<?php
// 每分鐘由排程執行：找出開著超過 N 秒的交易，有就印出來並以結束代碼 1 結束（排程看到 1 就通知）
require 'db.php';
$limit = (int)($argv[1] ?? 60);
$pdo = db('shop_admin');                     // 需要 PROCESS 權限才看得到別人的交易
$rows = $pdo->query("
    SELECT t.trx_mysql_thread_id AS thread, p.user, p.host, p.command,
           TIMESTAMPDIFF(SECOND, t.trx_started, NOW()) AS age_s,
           t.trx_rows_locked AS rows_locked, t.trx_rows_modified AS rows_modified,
           (SELECT COUNT(*) FROM information_schema.INNODB_LOCK_WAITS w
             WHERE w.blocking_trx_id = t.trx_id) AS blocking
    FROM information_schema.INNODB_TRX t
    JOIN information_schema.PROCESSLIST p ON p.id = t.trx_mysql_thread_id
    WHERE t.trx_started < NOW() - INTERVAL $limit SECOND
    ORDER BY t.trx_started")->fetchAll(PDO::FETCH_ASSOC);
if (!$rows) { echo now(), " OK：沒有超過 {$limit} 秒的交易\n"; exit(0); }
foreach ($rows as $r) {
    printf("%s 警告：連線 %d（%s@%s）的交易開了 %d 秒，%s，鎖住約 %d 列、改了 %d 列，有 %d 個交易在等它\n",
        now(), $r['thread'], $r['user'], $r['host'], $r['age_s'],
        $r['command'] === 'Sleep' ? '目前閒置' : '還在執行',
        $r['rows_locked'], $r['rows_modified'], $r['blocking']);
}
exit(1);
```

示範時把門檻設成 10 秒：先在沒有問題時跑一次，再讓「管理工具」開著交易、後台改用上面修改後的存檔，同時跑檢查：

```figure caption="實際執行結果：檢查程式指出連線 71 的交易閒置 14 秒、鎖住約 2008 列、有 1 個交易在等它；修改後的存檔等 5 秒就放棄，畫面給出看得懂的訊息" width="760"
<div style="font-family:var(--mono);font-size:13px;line-height:1.8;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere">
<div>09:15:34 OK：沒有超過 10 秒的交易</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">09:15:48 警告：連線 71（shop_admin@localhost:48200）的交易開了 14 秒，目前閒置，鎖住約 2008 列、改了 1 列，有 1 個交易在等它</div>
<div style="color:#8FA3AD">  結束代碼 1</div>
<div style="background:rgba(217,164,65,.22);border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;color:#fff">09:15:51 畫面顯示：這張訂單有人正在修改，請稍後再存一次（#42）</div>
<div style="color:#8FA3AD">  log：09:15:51 lock wait timeout: order=42</div>
</div>
```

正式環境的門檻要比系統裡最長的正常交易還長，例如夜間批次如果本來就會開著交易跑幾分鐘，就要排除它的帳號或拉高門檻，不然每天晚上都會收到誤報。這一點是依寫法推論，沒有實際模擬批次情境。

### 3. MariaDB：閒置太久的寫入交易自動中斷

MariaDB 有 `idle_write_transaction_timeout`：一個已經寫過資料的交易，閒置超過設定秒數，伺服器就中斷那個連線。示範時設成 10 秒：

```text
== MariaDB：閒置的寫入交易超過 10 秒自動中斷
09:16:14 管理工具：UPDATE 完成，影響 1 筆，還沒 commit
09:16:24 存檔 #42 成功，花了 8.0 秒
09:16:29 管理工具：回來按下 Commit，失敗：SQLSTATE[HY000]: General error: 2006 MySQL server has gone away
```

管理工具閒置滿 10 秒就被中斷，等在後面的存檔隨即成功。代價和 KILL 一樣：沒提交的修改被 rollback。這個設定是 MariaDB 才有的；本文沒有在 MySQL 上驗證有沒有對應的設定。數值同樣要比正常交易最長的閒置時間大，設太短會把正常的批次也切掉。

### 4. 人工改資料的規矩

這次的起點是人，不是程式，所以最有效的預防也在人：

- **每個人用自己的帳號連正式資料庫**，查到擋路的連線時，`user` 欄位就直接告訴你是誰。
- **管理工具維持自動提交**，或改完立刻 Commit 再離開座位。
- **先 SELECT 出主鍵，再用 `WHERE id = ?` 改**，不要在正式資料上用沒有索引的條件直接 UPDATE。

同樣的症狀也可能來自程式：交易開了以後去呼叫外部 API、寄信，或是例外發生時沒有 rollback、連線又被重複使用。檢查程式一樣會把它們列出來，差別是 `user` 會是網站的帳號。這部分本文沒有實際重現。

## 排查順序

```mermaid caption="遇到 1205 時的排查順序：先確認是在等鎖，再找出擋路的交易和它的主人，止血後補上預防"
flowchart TD
    A["存檔轉圈後出現 1205<br/>Lock wait timeout exceeded"] --> B["查 INNODB_TRX<br/>有沒有開很久的交易"]
    B --> C{"它的連線在做什麼"}
    C -->|"Sleep，交易開著"| D["看 user、host<br/>找出是誰、哪台電腦"]
    C -->|"還在執行"| E["看 trx_query<br/>是哪支程式的哪句 SQL"]
    D --> F["確認 rows_modified<br/>修改丟掉有沒有關係"]
    E --> F
    F --> G["KILL 或請本人提交<br/>通知對方重做"]
    G --> H["預防：縮短等待<br/>監控長交易、自動中斷閒置交易<br/>每人用自己的帳號"]
    B -->|"沒有長交易"| I["看 INNODB_LOCK_WAITS<br/>是否很多短交易搶同一列"]
```

## 學到什麼

- **1205 的意思是「在排隊」，不是「這句 SQL 壞了」。** 重開網站沒有用，因為擋路的交易不一定是網站開的。
- **PROCESSLIST 裡的 Sleep 不代表沒事。** 要和 INNODB_TRX 一起看，閒置但交易開著的連線，才是最常見的元兇。
- **沒有索引的 UPDATE 會鎖住它掃過的每一列。** 改 1 列鎖 2,000 列，連新增都被擋；加上索引後只鎖 3 列。
- **KILL 會把沒提交的修改一起丟掉。** 先看 `rows_modified`、找到改的人，再動手。
- **預防分三層：** 網站縮短等待並給看得懂的訊息、排程監控開太久的交易、資料庫端自動中斷閒置的寫入交易；最根本的還是人工改資料的規矩。

如果你的系統也會偶爾整片轉圈、log 裡出現 Lock wait timeout，問達工作室可以幫你在卡住的當下找出擋路的交易和它的來源，止血之後再補上監控與預防，讓下一次不必等一個小時。

> 本文的資料表與示範資料（MariaDB 10.11.14）、模擬管理工具的程式、存檔與新增查詢、三個診斷查詢、KILL、索引與隔離等級對照、修改後的存檔、長交易檢查程式與 `idle_write_transaction_timeout`，都在 Ubuntu 24.04 沙盒（PHP 8.3.6）實際執行過，文中的程式碼與執行時相同，輸出為實際輸出，數字未更動；結果圖是把終端機輸出重排成圖片，PROCESSLIST 表省略了 host 欄位，info 欄位截短。每段輸出來自不同次執行，所以連線編號與時間不連續。管理工具是用 PHP 的 `autocommit = 0` 連線模擬，沒有使用任何實際的資料庫管理軟體；`db.php` 只有連線設定與時間格式，文中省略。MySQL 8.0 的 `sys.innodb_lock_waits`、程式端長交易的情境，以及檢查程式在批次環境的門檻設定，沒有實際執行。
