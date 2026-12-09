---
title: 匯出 3,000 筆訂單，筆數完全對，會計卻找到 61 張重複、61 張不見：分頁匯出別再用 OFFSET 往後翻
date: 2026-12-09
category: 資料庫
summary: 每晚分頁匯出訂單給會計，筆數和後台一模一樣，內容卻有重複也有遺漏。這篇用一個示範情境，說明 OFFSET 分頁的兩個坑：排序欄位有重複值時每一頁的排法可能不同，以及一邊翻頁一邊標記「已匯出」會整頁跳過；最後改成用「上一頁最後一筆」接著抓，並用三個數字驗收。文中 PHP 與 SQL 都在 MariaDB 實際執行過。
---

會計早上傳來一句話：「昨天的訂單匯入後，金額合計比後台多了 2,151 元。」

匯出檔有 3,000 筆，後台當天也是 3,000 筆，筆數完全一樣。把匯出檔依單號排序一看，有些單號出現兩次，有些單號整張找不到。重複的和漏掉的剛好一樣多，所以只比筆數的時候，誰都沒發現。

匯出程式已經跑了很久，邏輯也很單純：照建立時間排序，一次抓 100 筆，抓完一頁換下一頁。這篇示範怎麼在測試環境把這個狀況重現出來、找出原因，再改成不會重複也不會漏的寫法。

以下的系統名稱、分店、單號與時間都是虛構的示範情境。文中的 PHP 與 SQL 都在 Ubuntu 24.04、PHP 8.3.6、MariaDB 10.11.14 實際執行過，輸出與文中相同。

## 示範環境

一家有 8 間分店的零售店，分店 POS 每 10 分鐘把這段時間的訂單整批上傳到總部資料庫，同一批訂單的 `created_at` 都是上傳的時間。示範資料是一天 3,000 張訂單，每批大約 80 張：

```sql
CREATE TABLE orders (
  id INT AUTO_INCREMENT PRIMARY KEY,
  order_no VARCHAR(20) NOT NULL,
  branch VARCHAR(10) NOT NULL,
  created_at DATETIME NOT NULL,
  amount INT NOT NULL
);
```

原本的匯出程式（節錄，示範資料表只有當天的訂單，所以省略日期條件）：

```php
// 原本的寫法：照建立時間排序，一頁一頁往後翻
for ($offset = 0; ; $offset += $pageSize) {
    $rows = $pdo->query("SELECT order_no, branch, created_at, amount FROM orders
                         ORDER BY created_at
                         LIMIT $pageSize OFFSET $offset")->fetchAll();
    if (!$rows) break;
    foreach ($rows as $r) fputcsv($out, $r);
}
```

## 第一步：別只比筆數，比三個數字

筆數對得上，只代表「列數」一樣。要確認內容一樣，至少再比兩個數字：不重複的單號有幾張、金額合計是多少。下面這支小程式把匯出檔和資料庫各算一次：

```php
<?php
// 用法：php check.php export-offset.csv
// 比對三個數字：筆數、不重複單號數、金額合計
$pdo = new PDO('mysql:host=localhost;dbname=shop;charset=utf8mb4', 'root', '');
$db = $pdo->query("SELECT COUNT(*) AS n, COUNT(DISTINCT order_no) AS d, SUM(amount) AS s
                   FROM orders")->fetch(PDO::FETCH_ASSOC);

$f = fopen($argv[1], 'r');
fgetcsv($f);
$seen = []; $n = 0; $sum = 0;
while (($r = fgetcsv($f)) !== false) {
    $n++; $sum += (int)$r[3];
    $seen[$r[0]] = ($seen[$r[0]] ?? 0) + 1;
}
$dup = array_keys(array_filter($seen, fn($c) => $c > 1));
$all = $pdo->query("SELECT order_no FROM orders")->fetchAll(PDO::FETCH_COLUMN);
$missing = array_values(array_diff($all, array_keys($seen)));

// 中文字在終端機佔兩格，用 mb_strwidth 算寬度再補空白
$pad = fn($s, $w) => $s . str_repeat(' ', $w - mb_strwidth($s));
echo $pad('', 12), $pad('資料庫', 12), "匯出檔\n";
echo $pad('筆數', 12), $pad(number_format($db['n']), 12), number_format($n), "\n";
echo $pad('不重複單號', 12), $pad(number_format($db['d']), 12), number_format(count($seen)), "\n";
echo $pad('金額合計', 12), $pad(number_format($db['s']), 12), number_format($sum), "\n";
echo '重複 ', number_format(count($dup)), ' 張', $dup ? '，例如 ' . implode(', ', array_slice($dup, 0, 3)) : '', "\n";
echo '漏掉 ', number_format(count($missing)), ' 張', $missing ? '，例如 ' . implode(', ', array_slice($missing, 0, 3)) : '', "\n";
```

```figure caption="實際執行結果：筆數一樣是 3,000，不重複單號只有 2,939，重複 61 張、漏掉 61 張" width="640"
<div style="font-family:var(--mono);font-size:14px;line-height:1.85;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD">$ php check.php export-offset.csv</div>
<div style="display:grid;grid-template-columns:7.5em 8em auto;"><span></span><span>資料庫</span><span>匯出檔</span></div>
<div style="display:grid;grid-template-columns:7.5em 8em auto;background:rgba(47,127,120,.35);border-left:3px solid #2F7F78;margin:0 -12px;padding:0 9px;color:#fff;"><span>筆數</span><span>3,000</span><span>3,000</span></div>
<div style="display:grid;grid-template-columns:7.5em 8em auto;background:rgba(176,58,46,.28);border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;color:#fff;"><span>不重複單號</span><span>3,000</span><span>2,939</span></div>
<div style="display:grid;grid-template-columns:7.5em 8em auto;background:rgba(176,58,46,.28);border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;color:#fff;"><span>金額合計</span><span>1,645,200</span><span>1,647,351</span></div>
<div>重複 61 張，例如 S000092, S000093, S000094</div>
<div>漏掉 61 張，例如 S000120, S000121, S000122</div>
</div>
```

金額合計這次有差，是因為重複和漏掉的訂單金額剛好不同；如果剛好接近，金額也可能看不出來。所以三個數字要一起看，**不重複單號數**是最直接的那一個。

## 第二步：重複的單號集中在哪裡

把重複的單號依建立時間和出現的頁數分組（每頁 100 筆）：

```text
2026-12-01 09:10:00  第 1、2 頁  21 張
2026-12-01 09:20:00  第 2、3 頁  39 張
2026-12-01 09:30:00  第 3、4 頁  1 張
```

規律很清楚：

- 重複的訂單都落在**兩頁的交界**，而且是同一批上傳、`created_at` 完全相同的訂單。
- 只有前 4 頁出事，後面 26 頁都正常。

## 原因一：排序欄位有重複值，每一頁的排法可能不一樣

`ORDER BY created_at` 只保證時間早的在前面。同一秒的 80 張訂單誰先誰後，資料庫沒有義務每次都排一樣。MySQL 官方文件在 LIMIT 最佳化的章節寫得很直接：多筆資料的 ORDER BY 欄位值相同時，伺服器可以用任何順序回傳，而且可能依執行計畫不同而不同。

OFFSET 分頁的每一頁都是一個**獨立的查詢**。第 1 頁取前 100 筆，第 2 頁跳過 100 筆再取 100 筆；如果兩次查詢對同一批訂單排出不同的先後，交界那一批就會有人被取兩次、有人一次都沒被取到。

在 MariaDB 可以用 `ANALYZE FORMAT=JSON` 看每一頁實際的排序方式：

```bash
for off in 0 100 200 300 400; do
  printf "OFFSET %-4s " $off
  mariadb shop -e "ANALYZE FORMAT=JSON
    SELECT order_no, branch, created_at, amount FROM orders
    ORDER BY created_at LIMIT 100 OFFSET $off\G" | grep -o '"r_used_priority_queue": [a-z]*'
done
```

```text
OFFSET 0    "r_used_priority_queue": true
OFFSET 100  "r_used_priority_queue": true
OFFSET 200  "r_used_priority_queue": true
OFFSET 300  "r_used_priority_queue": false
OFFSET 400  "r_used_priority_queue": false
```

在這個環境，前 3 頁要的筆數少（前 100、200、300 筆），資料庫用 priority queue 只挑出需要的筆數；第 4 頁開始改成整批排序。從結果看，挑的筆數不同、做法不同，同一秒訂單的先後也跟著不同，所以第 1～4 頁的交界出事；第 4 頁以後每頁都整批排序、排法一致，交界剛好對得上。

```mermaid caption="同一批 80 張訂單建立時間相同，第 1 頁和第 2 頁各自排序，挑到的不是同一批"
flowchart TB
    A["09:10 這一批 80 張訂單<br/>created_at 完全相同"] --> P1["第 1 頁的查詢<br/>照排法甲<br/>取這批的前 21 張"]
    A --> P2["第 2 頁的查詢<br/>照排法乙<br/>跳過 21 張、取剩下 59 張"]
    P1 --> R["兩次挑的不是同一組<br/>有的兩頁都有：重複<br/>有的兩頁都沒有：漏掉"]
    P2 --> R
```

這也是它難抓的原因：頁大小、資料量、有沒有索引，都會影響執行計畫。測試機資料少、整批排序，可能永遠重現不出來；正式機資料一多，換了排法就出現。

修法是讓排序**沒有平手**：在最後加上一個唯一的欄位，通常就是主鍵。

```sql
ORDER BY created_at, id
```

改完重跑同一支檢查程式，3,000 筆、不重複單號 3,000、金額合計 1,645,200，三個數字都對上了（結果見文末對照圖的第二列）。

## 原因二：一邊翻頁、一邊標記「已匯出」

故事還沒完。示範情境裡，後來有人想讓匯出可以「續跑」：加一個 `exported` 欄位，只抓還沒匯出的，每頁寫完就標記。排序也記得加上 `id` 了：

```php
// 改版後的寫法：只抓還沒匯出的，每頁寫完就標記
for ($offset = 0; ; $offset += $pageSize) {
    $rows = $pdo->query("SELECT id, order_no, branch, created_at, amount FROM orders
                         WHERE exported = 0
                         ORDER BY created_at, id
                         LIMIT $pageSize OFFSET $offset")->fetchAll();
    if (!$rows) break;
    foreach ($rows as $r) { $id = array_shift($r); fputcsv($out, $r); }
    $ids = implode(',', array_column($rows, 'id'));
    $pdo->exec("UPDATE orders SET exported = 1 WHERE id IN ($ids)");
}
```

跑完只匯出 1,500 筆，剛好一半，漏掉的第一張是 S000101。

問題在 `WHERE exported = 0` 和 OFFSET 一起用：第 1 頁標記完，「還沒匯出」的清單就少了 100 筆、整串往前移；第 2 頁卻還是跳過 100 筆，跳過的正是原本的第 101～200 筆。每翻一頁就漏一頁。

```mermaid caption="每標記一頁，符合條件的資料就往前移 100 筆，OFFSET 卻繼續往後跳"
flowchart TB
    S["還沒匯出：3,000 筆"] --> A1["第 1 頁：OFFSET 0<br/>取第 1～100 筆<br/>標記為已匯出"]
    A1 --> S2["還沒匯出：2,900 筆<br/>原本的第 101 筆變成清單第 1 筆"]
    S2 --> A2["第 2 頁：OFFSET 100<br/>跳過原本第 101～200 筆<br/>取到第 201～300 筆"]
    A2 --> R["每一輪都漏掉 100 筆<br/>最後只匯出 1,500 筆"]
```

同樣的事也會發生在「匯出途中有新資料插進前面」或「有資料被刪掉」的時候，只是表現成重複或漏掉幾筆，更難發現。

## 修正：記住上一頁最後一筆，從它後面接著抓

不要用「跳過幾筆」，改用「上一頁最後一筆是誰」來決定下一頁從哪裡開始。這種寫法常被叫做 keyset 分頁：

```php
// 修正後：排序加上唯一的 id，下一頁從「上一頁最後一筆之後」開始
$stmt = $pdo->prepare("SELECT id, order_no, branch, created_at, amount FROM orders
                       WHERE exported = 0
                         AND (created_at > :t OR (created_at = :t2 AND id > :id))
                       ORDER BY created_at, id
                       LIMIT $pageSize");
$lastTime = '1000-01-01 00:00:00';
$lastId = 0;
while (true) {
    $stmt->execute([':t' => $lastTime, ':t2' => $lastTime, ':id' => $lastId]);
    $rows = $stmt->fetchAll();
    if (!$rows) break;
    foreach ($rows as $r) { $id = array_shift($r); fputcsv($out, $r); }
    $ids = implode(',', array_column($rows, 'id'));
    $pdo->exec("UPDATE orders SET exported = 1 WHERE id IN ($ids)");
    $last = end($rows);
    $lastTime = $last['created_at'];
    $lastId = $last['id'];
}
```

幾個重點：

- 排序和條件用的是同一組欄位 `(created_at, id)`，而且這組欄位不會重複，下一頁的起點是明確的一筆資料。
- 標記 `exported` 不會影響下一頁，因為下一頁看的是「比上一筆大」，不是「跳過幾筆」。
- 這裡保留 `exported` 是有原因的：如果某間分店的 POS 晚了一小時才上傳，而且帶的是原本的時間，這批訂單的排序位置會落在游標**之前**，這一輪抓不到，但它們還是 `exported = 0`，下一次匯出會補上。這一點是依寫法推論，本文沒有實際模擬晚到的資料。
- 資料量大時，可以替 `(created_at, id)` 建索引，讓每一頁都能直接從起點往後讀。本文只有 3,000 筆，沒有測量效能差異。

四種寫法用同一支檢查程式驗收：

```figure caption="實際執行結果：原本的寫法重複與漏掉各 61 張；加上 id 後正確；再加上邊翻頁邊標記只剩一半；改成 keyset 分頁後三個數字全部對上" width="760"
<div style="font-family:var(--sans);font-size:15px;color:#1B2B3A;background:#F7F5F0;border-radius:10px;padding:20px 22px">
<table style="width:100%;margin:0;border-collapse:collapse;font-family:var(--sans);line-height:1.4;font-variant-numeric:tabular-nums">
<thead><tr style="text-align:left;border-bottom:2px solid #1B2B3A">
<th style="padding:8px 6px">寫法</th><th style="padding:8px 6px;text-align:right">筆數</th><th style="padding:8px 6px;text-align:right">不重複單號</th><th style="padding:8px 6px;text-align:right">金額合計</th><th style="padding:8px 6px;text-align:right">重複／漏掉</th></tr></thead>
<tbody>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(176,58,46,.10)"><td style="vertical-align:middle;font-family:var(--sans);padding:8px 6px">1. ORDER BY created_at＋OFFSET</td><td style="vertical-align:middle;font-family:var(--sans);padding:8px 6px;text-align:right">3,000</td><td style="vertical-align:middle;font-family:var(--sans);padding:8px 6px;text-align:right;color:#B03A2E;font-weight:700">2,939</td><td style="vertical-align:middle;font-family:var(--sans);padding:8px 6px;text-align:right;color:#B03A2E;font-weight:700">1,647,351</td><td style="vertical-align:middle;font-family:var(--sans);padding:8px 6px;text-align:right">61／61</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="vertical-align:middle;font-family:var(--sans);padding:8px 6px">2. 加上 id＋OFFSET</td><td style="vertical-align:middle;font-family:var(--sans);padding:8px 6px;text-align:right">3,000</td><td style="vertical-align:middle;font-family:var(--sans);padding:8px 6px;text-align:right">3,000</td><td style="vertical-align:middle;font-family:var(--sans);padding:8px 6px;text-align:right">1,645,200</td><td style="vertical-align:middle;font-family:var(--sans);padding:8px 6px;text-align:right">0／0</td></tr>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(176,58,46,.10)"><td style="vertical-align:middle;font-family:var(--sans);padding:8px 6px">3. 加上 id＋OFFSET＋邊翻邊標記</td><td style="vertical-align:middle;font-family:var(--sans);padding:8px 6px;text-align:right;color:#B03A2E;font-weight:700">1,500</td><td style="vertical-align:middle;font-family:var(--sans);padding:8px 6px;text-align:right;color:#B03A2E;font-weight:700">1,500</td><td style="vertical-align:middle;font-family:var(--sans);padding:8px 6px;text-align:right;color:#B03A2E;font-weight:700">822,750</td><td style="vertical-align:middle;font-family:var(--sans);padding:8px 6px;text-align:right">0／1,500</td></tr>
<tr style="background:rgba(47,127,120,.14)"><td style="vertical-align:middle;font-family:var(--sans);padding:8px 6px;font-weight:700">4. keyset 分頁＋標記</td><td style="vertical-align:middle;font-family:var(--sans);padding:8px 6px;text-align:right">3,000</td><td style="vertical-align:middle;font-family:var(--sans);padding:8px 6px;text-align:right">3,000</td><td style="vertical-align:middle;font-family:var(--sans);padding:8px 6px;text-align:right">1,645,200</td><td style="vertical-align:middle;font-family:var(--sans);padding:8px 6px;text-align:right;color:#2F7F78;font-weight:700">0／0</td></tr>
</tbody></table>
<div style="margin-top:12px;font-size:13px;color:#5B6B73">資料庫：3,000 筆、不重複單號 3,000、金額合計 1,645,200。四種寫法各重跑兩次，結果相同。</div>
</div>
```

## 用框架的話

Laravel 的 `chunk()` 也是用 OFFSET 分頁。官方文件提醒：如果一邊分批讀、一邊更新會影響查詢條件的欄位，結果可能出乎預期，這種情況要改用 `chunkById()`，它會依主鍵「比上一批最後一筆大」來取下一批。寫起來大概是這樣（本文環境沒有 Laravel，這段**未實際執行**）：

```php
// Laravel 查詢產生器（未實際執行）
DB::table('orders')->where('exported', 0)
    ->chunkById(100, function ($orders) {
        // 寫入匯出檔……
        DB::table('orders')->whereIn('id', $orders->pluck('id'))->update(['exported' => 1]);
    });
```

要注意 `chunkById()` 是照 `id` 排，不是照建立時間。如果匯出檔一定要依時間排序，就照上面的寫法自己帶 `(created_at, id)`。SQL Server 的官方文件也寫明：用 `OFFSET ... FETCH` 分頁要得到穩定的結果，翻頁期間資料不能變動，ORDER BY 也要包含保證唯一的欄位或欄位組合。keyset 寫法在 SQL Server 也一樣適用；這部分沒有在本文環境執行。

## 學到什麼

- **筆數對不代表資料對。** 匯出、搬資料、同步之後，至少比筆數、不重複鍵值數、金額合計三個數字。
- **ORDER BY 要能唯一決定順序。** 排序欄位會重複（時間、日期、狀態），最後一律補上主鍵。
- **OFFSET 只適合「看」，不適合「搬」。** 畫面上的分頁偶爾差一筆，使用者重新整理就好；匯出和批次一筆都不能錯。
- **一邊讀一邊改條件欄位，就別用 OFFSET。** 改用「上一頁最後一筆」接著抓。
- **跑過不代表沒問題。** 這個錯跟執行計畫有關，換頁大小、資料量變多都可能讓它突然出現，所以驗收要靠比對，不要靠「之前都正常」。

如果你的系統也有「匯出筆數對、對帳卻對不上」的情況，問達工作室可以幫你找出是哪一段分頁或同步出了錯，補上對帳檢查，再把匯出改成重跑幾次都一樣的寫法。

> 本文的資料表與示範資料（MariaDB 10.11.14）、四種匯出寫法、檢查程式與 `ANALYZE` 查詢（PHP 8.3.6），都在 Ubuntu 24.04 沙盒上實際執行過，文中的輸出與實際輸出相同；兩張結果圖是把終端機輸出重排成圖片，數字未更動。匯出程式是節錄，不是完整檔案；分組重複單號的程式只列出執行結果。哪幾頁使用 priority queue 是這個環境的觀察，換版本、資料量或設定可能不同。晚到資料的處理是依寫法推論，沒有實際模擬。Laravel、SQL Server 的部分沒有實際執行。
