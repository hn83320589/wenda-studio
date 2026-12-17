---
title: 營運庫 2,001 張訂單、報表庫只有 2,000 張，同步紀錄卻每次都成功：用 updated_at 做增量同步的三個坑
date: 2026-12-17
category: 自動化
summary: 每 5 分鐘把「上次之後改過的訂單」同步到報表庫，程式從沒報錯，報表卻偶爾少一兩張、每次少的還不一樣。這篇用一個示範情境把三個坑實際重現：水位存成程式自己的時間、同一秒的資料被「>」排除、交易晚提交讓舊時間的資料晚出現；再拿同步紀錄判斷每一筆是怎麼被跳過的，最後改成往回重讀一段並每天對帳。文中 PHP 與 SQL 都在 MariaDB 實際執行過。
---

老闆早上看報表，昨天的已付款訂單是 1,100 張；會計從後台匯出來對帳，是 1,102 張。差兩張，金額差 1,780 元。

報表不是直接查營運資料庫，而是另一個報表庫。中間有一支同步程式，每 5 分鐘把「上次同步之後改過的訂單」搬過去。這支程式跑了很久，排程紀錄每一次都是成功，從來沒有報錯。

更麻煩的是，差異不固定：有幾天完全對得上，有幾天少一兩張，少掉的訂單也看不出共同點。這篇示範怎麼把它在測試環境重現、從同步紀錄找出每一筆是怎麼被跳過的，再改成不會漏的寫法。

以下的系統名稱、單號與時間都是虛構的示範情境。文中的 PHP 與 SQL 都在 Ubuntu 24.04、PHP 8.3.6、MariaDB 10.11.14 實際執行過，輸出與文中相同。

## 示範環境

營運庫的訂單表有一個 `updated_at`，新增和修改時由資料庫自動填上當下時間；報表庫有一份訂單副本、一張記錄同步進度的 `sync_state`，以及每次同步留下的 `sync_log`：

```sql
CREATE TABLE shop.orders (
  id INT AUTO_INCREMENT PRIMARY KEY,
  order_no VARCHAR(20) NOT NULL,
  status VARCHAR(10) NOT NULL,          -- pending 待付款、paid 已付款、shipped 已出貨、cancelled 已取消
  amount INT NOT NULL,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  KEY ix_updated (updated_at, id)
);

CREATE TABLE report.sync_log (
  run_no INT AUTO_INCREMENT PRIMARY KEY,
  read_at DATETIME NOT NULL,     -- 開始讀取的時間
  from_time DATETIME NOT NULL,   -- 這次從哪裡開始讀
  to_time DATETIME NOT NULL,     -- 這次存下的水位
  to_id INT NOT NULL,
  rows_read INT NOT NULL
);
```

「水位」指的是同步程式記住的「上次讀到哪裡」，下一次從它後面接著讀。原本的同步程式（節錄）：

```php
// 寫法一：抓「上次執行之後」改過的全部訂單，水位存程式跑完的時間
$stmt = $pdo->prepare("SELECT id, order_no, status, amount, updated_at FROM shop.orders
                       WHERE updated_at > :t ORDER BY updated_at");
$stmt->execute([':t' => $t]);
$rows = $stmt->fetchAll();
foreach ($rows as $r) { $upsert->execute($r); $n++; }
sleep(2);                                    // 模擬寫入報表庫、重算彙總花的時間
$t = date('Y-m-d H:i:s');
```

`$upsert` 是 `INSERT ... ON DUPLICATE KEY UPDATE`：報表庫沒有這張就新增，有就覆蓋。示範用 2,000 張訂單，再用一支 bash 腳本照同一條時間線製造異動，中間穿插同步。正式環境是每 5 分鐘一次，這裡縮短成幾秒：

```bash
echo "[2] 後台批次出貨：一個 UPDATE 改 700 張"
q "UPDATE orders SET status = 'shipped' WHERE id <= 700"
sleep 2
php sync.php $MODE
sleep 2

echo "[3] 同步寫入報表庫的途中，有一張新訂單成立"
php sync.php $MODE &
sleep 1
q "INSERT INTO orders (order_no, status, amount) VALUES ('S002001', 'paid', 1280)"
wait $!
sleep 2

echo "[4] 付款交易：先改狀態，等金流回應 6 秒才提交；這段時間另一張訂單被取消"
q "START TRANSACTION; UPDATE orders SET status = 'paid' WHERE id = 1900; DO SLEEP(6); COMMIT;" &
TX=$!
sleep 2
q "UPDATE orders SET status = 'cancelled' WHERE id = 1950"
sleep 1
php sync.php $MODE
wait $TX
```

（節錄，前後還有第一次全部載入，以及最後再跑兩次同步。`q` 是執行一段 SQL 的小函式。）

## 第一步：先確認少了什麼，別只看「同步成功」

同步程式的「成功」只代表它讀到的那些都寫進去了，不代表它該讀的都讀到了。所以第一步是拿兩邊直接比：筆數、各狀態筆數、營收合計，再逐筆找出不一致的訂單。逐筆比對的 SQL 是這段：

```sql
SELECT o.order_no, o.status, c.status AS copy_status
FROM shop.orders o LEFT JOIN report.orders_copy c ON c.id = o.id
WHERE c.id IS NULL OR c.status <> o.status OR c.amount <> o.amount OR c.updated_at <> o.updated_at
ORDER BY o.id;
```

```figure caption="實際執行結果：寫法一跑完整條時間線，報表庫少一張訂單、另一張狀態停在待付款" width="640"
<div style="font-family:var(--mono);font-size:14px;line-height:1.85;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD">$ php check.php</div>
<div style="display:grid;grid-template-columns:6.5em 7.5em auto;"><span></span><span>營運庫</span><span>報表庫</span></div>
<div style="display:grid;grid-template-columns:6.5em 7.5em auto;background:rgba(176,58,46,.28);border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;color:#fff;"><span>訂單數</span><span>2,001</span><span>2,000</span></div>
<div style="display:grid;grid-template-columns:6.5em 7.5em auto;background:rgba(176,58,46,.28);border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;color:#fff;"><span>已付款</span><span>1,102</span><span>1,100</span></div>
<div style="display:grid;grid-template-columns:6.5em 7.5em auto;"><span>已出貨</span><span>700</span><span>700</span></div>
<div style="display:grid;grid-template-columns:6.5em 7.5em auto;background:rgba(176,58,46,.28);border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;color:#fff;"><span>營收合計</span><span>2,611,780</span><span>2,610,000</span></div>
<div>不一致 2 張</div>
<div>&nbsp;&nbsp;S001900&nbsp;&nbsp;營運庫 paid，報表庫 pending</div>
<div>&nbsp;&nbsp;S002001&nbsp;&nbsp;營運庫 paid，報表庫 沒有這張</div>
</div>
```

兩張的情況不一樣：S002001 是整張沒有過去，S001900 是有過去、但停在舊狀態。後者光比訂單數永遠看不出來，這也是為什麼要逐筆比。

## 第二步：拿同步紀錄，判斷每一筆是怎麼被跳過的

只知道少了哪幾張還不夠，要知道「為什麼這一張沒被讀到」。判斷的依據是兩個時間：這張訂單的 `updated_at`，以及每次同步「幾點開始讀」、「水位存成幾點」。所以 `sync_log` 很重要；沒有這張表的系統，第一件事就是補上它。

下面這支小程式，對每一張不一致的訂單，找出第一個「水位已經越過它」的同步，再分三種情況：

```php
<?php
// 用法：php diagnose.php
// 拿不一致訂單的 updated_at，對照每次同步的紀錄，判斷它是怎麼被跳過的
$pdo = new PDO('mysql:host=localhost;charset=utf8mb4', 'root', '', [
    PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
    PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC,
]);
$runs = $pdo->query("SELECT * FROM report.sync_log ORDER BY run_no")->fetchAll();
$diff = $pdo->query("SELECT o.order_no, o.updated_at
    FROM shop.orders o LEFT JOIN report.orders_copy c ON c.id = o.id
    WHERE c.id IS NULL OR c.status <> o.status OR c.amount <> o.amount OR c.updated_at <> o.updated_at
    ORDER BY o.updated_at, o.id")->fetchAll();

$groups = [];
foreach ($diff as $d) {
    $u = $d['updated_at'];
    $why = null;
    $hms = fn($dt) => substr($dt, 11);
    // 找第一個「存下的水位已經越過這筆」的同步
    foreach ($runs as $r) {
        if ($r['to_time'] < $u) continue;
        if ($r['to_time'] === $u) {
            $why = "和第 {$r['run_no']} 次存下的水位同一秒，下一次用 > 比較就被排除";
        } elseif ($u >= $r['read_at']) {
            $why = "第 {$r['run_no']} 次 {$hms($r['read_at'])} 開始讀取之後才更新，水位卻存成 {$hms($r['to_time'])}";
        } else {
            $why = "第 {$r['run_no']} 次 {$hms($r['read_at'])} 讀取時應該已經存在，卻沒有讀到";
        }
        break;
    }
    $why ??= '還沒有任何一次同步的水位越過它';
    $groups[$why][] = $d;
}
foreach ($groups as $why => $rows) {
    $first = $rows[0];
    $label = count($rows) === 1 ? $first['order_no'] : count($rows) . " 張（例如 {$first['order_no']}）";
    echo "{$label}  更新於 ", substr($first['updated_at'], 11), "\n  → {$why}\n";
}
```

```figure caption="實際執行結果：兩張訂單被跳過的原因不同" width="720"
<div style="font-family:var(--mono);font-size:14px;line-height:1.85;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD">$ php diagnose.php</div>
<div style="color:#fff">S002001&nbsp;&nbsp;更新於 09:04:49</div>
<div style="border-left:3px solid #D9A441;margin:0 -12px 6px;padding:0 9px;">&nbsp;&nbsp;→ 第 3 次 09:04:48 開始讀取之後才更新，水位卻存成 09:04:50</div>
<div style="color:#fff">S001900&nbsp;&nbsp;更新於 09:04:52</div>
<div style="border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;">&nbsp;&nbsp;→ 第 4 次 09:04:55 讀取時應該已經存在，卻沒有讀到</div>
</div>
```

## 坑一：水位存成「程式跑完的時間」

S002001 是 09:04:49 成立的。第 3 次同步 09:04:48 就讀完了，接著花兩秒寫進報表庫，最後把水位存成跑完的 09:04:50。下一次從 09:04:50 之後讀，09:04:49 這張就永遠不會被讀到。

「上次執行時間」聽起來很直覺，但同步程式讀取和存水位之間一定有空檔：寫入報表庫、重算彙總、網路慢一點，都會拉長這段時間。這段時間內成立或修改的資料，全部掉進縫裡。如果水位用的是程式主機的時間，而不是資料庫的時間，兩台主機的時鐘差幾秒，也會造成一樣的結果（這一點是依寫法推論，示範環境兩者在同一台機器）。

修法：水位不要記「我什麼時候跑的」，改記「我讀到的資料最新到哪裡」，也就是讀到的最大 `updated_at`。

## 坑二：同一秒有很多筆，用「>」接著讀會漏

改成存最大 `updated_at` 之後，順手把讀取改成每批 500 筆，避免資料多時一次全部載入記憶體：

```php
// 寫法二：分批讀，水位存讀到的最大 updated_at，用 > 接著讀
$stmt = $pdo->prepare("SELECT id, order_no, status, amount, updated_at FROM shop.orders
                       WHERE updated_at > :t ORDER BY updated_at LIMIT $batch");
$stmt->execute([':t' => $t]);
```

同一條時間線再跑一次，S002001 這次沒漏了，但報表上的已出貨從 700 張變成 500 張：

```text
200 張（例如 S000501）  更新於 09:05:10
  → 和第 2 次存下的水位同一秒，下一次用 > 比較就被排除
S001900  更新於 09:05:20
  → 第 4 次 09:05:23 讀取時應該已經存在，卻沒有讀到
```

後台批次出貨是一個 `UPDATE` 改 700 張，700 張的 `updated_at` 都是同一秒。第一批讀了 500 張，水位停在 09:05:10；下一批條件是「大於 09:05:10」，剩下 200 張剛好等於，被排除了。

`DATETIME` 只到秒，批次作業、匯入、一次改很多筆的操作都會讓很多筆落在同一秒。換成更細的時間精度可以降低機率，但不能保證不重複。

修法和[分頁匯出那篇](https://hn83320589.github.io/wenda-studio/blog/offset-pagination-export/)一樣：水位改成 `(updated_at, id)` 一組，同一秒的用 `id` 接著讀。

```php
// 寫法三、四：水位是 (updated_at, id) 一組，同一秒的用 id 接著讀
$stmt = $pdo->prepare("SELECT id, order_no, status, amount, updated_at FROM shop.orders
                       WHERE updated_at > :t OR (updated_at = :t2 AND id > :id)
                       ORDER BY updated_at, id LIMIT $batch");
$stmt->execute([':t' => $t, ':t2' => $t, ':id' => $id]);
```

## 坑三：交易晚提交，舊時間的資料晚出現

改成寫法三，700 張都過去了，S002001 也在，只剩 S001900 還是漏。它三次都被歸在同一類：「讀取時應該已經存在，卻沒有讀到」。

S001900 是付款流程改的。這段流程在交易裡先把狀態改成已付款，再等金流回應，6 秒後才提交。關鍵在於：

- `updated_at` 填的是 `UPDATE` 執行那一刻的時間，不是提交的時間。S001900 的 `updated_at` 是 09:05:49，但它 6 秒後才提交。
- 同步程式 09:05:52 讀取時，這筆還沒提交，讀到的是舊版本（待付款、舊的 `updated_at`），不在讀取範圍裡。MariaDB 預設的隔離等級下，一般的 `SELECT` 不會等別人的交易，所以同步程式也不會卡住或報錯。
- 這段時間另一張訂單 S001950 被取消並立刻提交，`updated_at` 比 09:05:49 晚。同步程式讀到它，水位就往前推過了 09:05:49。
- 等 S001900 提交，它帶著一個「比水位還早」的時間出現，之後每一次同步都從水位之後讀，再也碰不到它。

```mermaid caption="付款交易先寫下時間、晚了 6 秒才提交；提交時水位已經越過那個時間"
sequenceDiagram
    participant P as 付款交易
    participant DB as 營運庫
    participant S as 同步程式
    P->>DB: 09:05:49 UPDATE S001900 為已付款（尚未提交）
    Note over DB: 另一張 S001950 取消，<br/>09:05:51 提交
    S->>DB: 09:05:52 讀取水位之後的資料
    DB-->>S: 只看得到已提交的 S001950
    Note over S: 水位存成 09:05:51
    P->>DB: 09:05:55 COMMIT
    Note over DB: S001900 帶著 09:05:49 出現，<br/>早於水位，之後再也讀不到
```

這就是「每次少的不一樣」的來源：要剛好有交易跨過同步的那一刻，才會漏。交易越長、同步越頻繁，越容易遇到。

## 修正：每次往回多讀一段，再每天對帳

晚提交沒辦法靠調整水位的寫法解決，因為讀取當下資料就是看不到。做法是接受「會有晚到的資料」，每次同步從水位**往回**多讀一段：

```php
if ($mode === 'overlap') {                       // 寫法四：每次往回多讀一段，再用 id 接著翻頁
    $t = date('Y-m-d H:i:s', strtotime($t) - $overlap);
    $id = 0;
}
```

示範裡 `$overlap` 是 600 秒（10 分鐘）。重讀到的資料大多已經同步過，因為報表庫用的是 upsert，重寫一次結果不變；晚提交的那筆會在下一次同步被撈到。水位一樣存讀到的最大 `(updated_at, id)`，不存程式時間。

四種寫法跑同一條時間線，用同一支檢查程式驗收：

```figure caption="實際執行結果：四種寫法跑同一條時間線；營運庫是 2,001 張、已付款 1,102、已出貨 700，表內是報表庫的數字" width="720"
<div style="font-family:var(--sans);font-size:15px;color:#1B2B3A;background:#F7F5F0;border-radius:10px;padding:20px 22px">
<table style="width:100%;margin:0;border-collapse:collapse;font-family:var(--sans);line-height:1.4;font-variant-numeric:tabular-nums">
<thead><tr style="text-align:left;border-bottom:2px solid #1B2B3A">
<th style="padding:8px 6px">寫法</th><th style="padding:8px 6px;text-align:right">訂單</th><th style="padding:8px 6px;text-align:right">已付款</th><th style="padding:8px 6px;text-align:right">已出貨</th><th style="padding:8px 6px;text-align:right">不一致</th></tr></thead>
<tbody>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(176,58,46,.10)"><td style="padding:8px 6px">1. 水位存程式時間</td><td style="padding:8px 6px;text-align:right;color:#B03A2E;font-weight:700">2,000</td><td style="padding:8px 6px;text-align:right;color:#B03A2E;font-weight:700">1,100</td><td style="padding:8px 6px;text-align:right">700</td><td style="padding:8px 6px;text-align:right">2</td></tr>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(176,58,46,.10)"><td style="padding:8px 6px">2. 最大 updated_at＋分批</td><td style="padding:8px 6px;text-align:right">2,001</td><td style="padding:8px 6px;text-align:right;color:#B03A2E;font-weight:700">1,301</td><td style="padding:8px 6px;text-align:right;color:#B03A2E;font-weight:700">500</td><td style="padding:8px 6px;text-align:right">201</td></tr>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(176,58,46,.10)"><td style="padding:8px 6px">3. (updated_at, id)</td><td style="padding:8px 6px;text-align:right">2,001</td><td style="padding:8px 6px;text-align:right;color:#B03A2E;font-weight:700">1,101</td><td style="padding:8px 6px;text-align:right">700</td><td style="padding:8px 6px;text-align:right">1</td></tr>
<tr style="background:rgba(47,127,120,.14)"><td style="padding:8px 6px;font-weight:700">4. 再往回重讀 10 分鐘</td><td style="padding:8px 6px;text-align:right">2,001</td><td style="padding:8px 6px;text-align:right">1,102</td><td style="padding:8px 6px;text-align:right">700</td><td style="padding:8px 6px;text-align:right;color:#2F7F78;font-weight:700">0</td></tr>
</tbody></table>
<div style="margin-top:12px;font-size:13px;color:#5B6B73">寫法二的已付款比營運庫多，是因為 200 張已出貨的訂單在報表庫還停在已付款。</div>
</div>
```

往回重讀不是免費的，有三件事要想清楚：

- **窗口要比最長的交易還長。** 示範的交易只有 6 秒，10 分鐘綽綽有餘；如果系統裡有跑半小時的批次交易，窗口就要跟著拉長。MariaDB 可以從 `information_schema.innodb_trx` 看目前開著的交易從什麼時候開始：

  ```sql
  SELECT trx_id, trx_started, trx_rows_modified FROM information_schema.innodb_trx ORDER BY trx_started;
  ```

  在本文環境實際執行時，`trx_started` 顯示的是主機的系統時區（UTC），不是連線設定的 +08:00，拿來和 `NOW()` 相減會差 8 小時，看的時候要留意。
- **每次會多讀一些資料。** 示範裡寫法四每次同步都多讀了約 700 筆。窗口內資料量大時，要確認 `(updated_at, id)` 有索引、報表庫的 upsert 撐得住。
- **長交易本身也該處理。** 在資料庫交易裡等外部金流回應，除了害同步漏資料，也會長時間鎖住那張訂單。把外部呼叫移到交易外，可以參考[訂單通知信用 outbox 表那篇](https://hn83320589.github.io/wenda-studio/blog/outbox-order-email/)的思路。

窗口再長，也只能擋住「晚幾分鐘」的資料。所以最後一道防線是**每天對帳**：每天夜裡用上面的檢查程式，比對前一天的筆數、各狀態筆數、營收合計，對不上就把那一天整段重新同步一次並通知負責人。這一段本文只有檢查程式實際執行過，依日期重同步與通知沒有實作。

```mermaid caption="修正後的同步：每次往回重讀一段、水位存讀到的最大值；每天再對帳一次兜底"
flowchart TB
    A["讀取水位 (updated_at, id)"] --> B["往回退 10 分鐘<br/>從那裡開始讀"]
    B --> C["依 (updated_at, id) 分批讀<br/>每批 500 筆"]
    C --> D["upsert 寫進報表庫<br/>重讀到的資料結果不變"]
    D --> E["水位存讀到的最大<br/>(updated_at, id)"]
    E --> F["寫一筆 sync_log<br/>讀取時間、起點<br/>水位、筆數"]
    F -.->|5 分鐘後| A
    G["每天夜裡對帳<br/>筆數、各狀態筆數<br/>營收合計"] -->|對不上| H["那一天整段重新同步<br/>並通知負責人"]
```

## 其他資料庫與做法

- **SQL Server 的 rowversion 也一樣。** `rowversion` 是寫入時就給值，交易沒提交前，比它大的值可能已經被別人提交了。微軟官方文件寫明：`MIN_ACTIVE_ROWVERSION()` 回傳目前資料庫中「還沒提交的交易所用的最小 rowversion」，同步程式如果改用 `@@DBTS`，可能漏掉同步當下還沒提交的異動。做法是這次只讀到 `MIN_ACTIVE_ROWVERSION()` 之前為止。這部分沒有在本文環境執行。
- **`updated_at` 看不到刪除。** 營運庫直接 `DELETE` 的資料，增量同步永遠讀不到，報表庫會一直留著。要嘛改成軟刪除（標記狀態），要嘛另外記一張刪除紀錄表；每天對帳的筆數比對也會抓到這種差異（依寫法推論，本文沒有模擬刪除）。
- **資料量很大或要求一筆都不能漏時**，可以考慮讀資料庫的異動紀錄（例如 MySQL／MariaDB 的 binlog、SQL Server 的 Change Tracking 或 CDC），不靠時間欄位。這類做法的設定與維護成本較高，本文沒有示範。

## 學到什麼

- **「同步成功」只代表讀到的都寫進去了。** 要知道有沒有漏，只能拿兩邊直接比：筆數、各狀態筆數、金額，再逐筆比。
- **水位記「讀到哪裡」，不記「幾點跑的」。** 讀取和存水位之間的空檔，就是漏資料的縫。
- **時間欄位會重複。** 水位要用 `(updated_at, id)` 一組，跟分頁匯出是同一件事。
- **`updated_at` 是寫入的時間，不是提交的時間。** 有交易跨過同步的那一刻，就可能出現「比水位還早」的資料，所以要往回重讀一段，並讓寫入可以重複執行。
- **留下每次同步的紀錄。** 有 `sync_log`，漏掉的每一筆都能說出是怎麼漏的；沒有它，只能猜。

如果你的報表或同步資料也有「偶爾少幾筆、每次少的不一樣」的情況，問達工作室可以先拿兩邊的資料比出差在哪、判斷是哪一種漏法，再把同步改成可以重跑、每天自己對帳的寫法。

> 本文的資料表與示範資料、四種同步寫法、時間線腳本、`check.php` 與 `diagnose.php`，都在 Ubuntu 24.04 沙盒（PHP 8.3.6、MariaDB 10.11.14，PHP 與 MariaDB 時區都設為 +08:00）上實際執行過，文中的輸出與實際輸出相同；兩張終端機結果圖與對照表是把實際輸出重排成圖片，數字未更動。同步程式與時間線腳本是節錄；「寫入報表庫的時間」是用 `sleep(2)` 模擬，「等金流回應」是用 `SLEEP(6)` 模擬。各次同步的時間是當次執行的實際時間，重跑時時間會不同、筆數相同。`innodb_trx` 查詢實際執行過；程式主機與資料庫時鐘不同步、刪除資料的影響是依寫法推論。SQL Server 的 `MIN_ACTIVE_ROWVERSION()` 依微軟官方文件，沒有實際執行；依日期重同步與通知沒有實作。
