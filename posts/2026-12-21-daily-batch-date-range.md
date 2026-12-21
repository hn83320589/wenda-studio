---
title: 月報 3,203 張、日結加總 3,303 張、直接查訂單是 3,304 張：每日批次的日期範圍別用 BETWEEN，要算哪一天也別讓「現在」決定
date: 2026-12-21
category: 排程與批次
summary: 同一個月的營收，月報、每日日結加總、直接查訂單表三個數字都不一樣；同一週，日結失敗後手動重跑顯示「完成」，那一天卻還是空的。這篇用一個示範情境把三個日期坑實際重現：BETWEEN 漏掉最後一天、23:59:59 漏掉最後一秒、補跑時用「昨天」算成別天；最後把批次改成可以指定日期、補跑一段期間，並能自己對帳。文中 PHP 與 SQL 都在 MariaDB 實際執行過。
---

12 月初，會計對 11 月的帳，拿到三個數字：

- 月報：3,203 張，營收 5,299,040 元
- 每天的日結加起來：3,303 張，5,442,770 元
- 從後台直接查 11 月的已付款訂單：3,304 張，5,444,450 元

三個數字都不一樣，最大差了 14 萬多元。

同一週還有另一件事：12/11（週五）凌晨的日結批次失敗，週六早上看到失敗通知，手動重跑一次，紀錄顯示「日結完成」。但 12 月的營收圖上，12/10 那天還是空的。

這兩件事看起來無關，其實是同一類問題：**程式怎麼決定「要算哪一段時間」**。這篇把三個坑在測試環境實際重現，再把批次改成不會再出這種錯的寫法。

以下的系統名稱、單號、金額與時間都是虛構的示範情境。文中的 PHP 與 SQL 都在 Ubuntu 24.04、PHP 8.3.6、MariaDB 10.11.14 實際執行過，輸出與文中相同。

## 示範環境

訂單表的付款時間來自金流的回呼，存到毫秒；日結表每天一列，記那一天的張數與營收：

```sql
CREATE TABLE orders (
  id INT AUTO_INCREMENT PRIMARY KEY,
  order_no VARCHAR(20) NOT NULL,
  amount INT NOT NULL,
  paid_at DATETIME(3) NOT NULL,      -- 金流回呼的付款時間，含毫秒
  KEY ix_paid (paid_at)
);
CREATE TABLE daily_sales (
  biz_date DATE PRIMARY KEY,         -- 營業日
  order_count INT NOT NULL,
  revenue INT NOT NULL,
  computed_at DATETIME NOT NULL      -- 這一列是什麼時候算的
);
```

示範資料是 11/01 到 12/12 早上的 4,664 張訂單，用固定的亂數種子產生，每天 90～130 張，其中有一張剛好在 11/30 23:59:59.640 付款。

原本的日結批次每天 00:30 由排程執行：

```php
<?php
// 原本的日結批次：每天 00:30 由排程執行，算「昨天」的已付款訂單
$log = fopen(__DIR__ . '/daily_sales.log', 'a');
try {
    $pdo = new PDO('mysql:host=' . (getenv('DB_HOST') ?: 'localhost') . ';dbname=shop;charset=utf8mb4', 'root', '',
                   [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
    $day = date('Y-m-d', strtotime('yesterday'));
    $row = $pdo->query("SELECT COUNT(*) AS n, COALESCE(SUM(amount), 0) AS revenue FROM orders
                        WHERE paid_at BETWEEN '$day 00:00:00' AND '$day 23:59:59'")->fetch();
    $pdo->prepare("REPLACE INTO daily_sales VALUES (?, ?, ?, ?)")
        ->execute([$day, $row["n"], $row["revenue"], date("Y-m-d H:i:s")]);
    fwrite($log, date('Y-m-d H:i:s') . " 日結完成\n");
} catch (Throwable $e) {
    fwrite($log, date('Y-m-d H:i:s') . " 日結失敗：" . $e->getMessage() . "\n");
    exit(1);
}
```

月報則是另一支程式，直接查訂單表：

```sql
SELECT COUNT(*), SUM(amount) FROM orders
WHERE paid_at BETWEEN '2026-11-01' AND '2026-11-30';
```

為了重現「每天 00:30 跑一次」，示範用 `faketime` 把程式的時間依序設成 11/02 到 12/12 的 00:30 各跑一次。12/11 那一晚把資料庫位址指到一個連不上的地方，模擬當晚資料庫維護；最後在 12/12 09:10 再手動重跑一次。

## 第一步：三個數字放在一起比

先別急著改程式，把三種算法放進同一段 SQL，同時跑：

```sql
SELECT '月報（BETWEEN 日期）' AS 來源, COUNT(*) AS 張數, SUM(amount) AS 營收 FROM orders
 WHERE paid_at BETWEEN '2026-11-01' AND '2026-11-30'
UNION ALL
SELECT '日結加總', SUM(order_count), SUM(revenue) FROM daily_sales
 WHERE biz_date BETWEEN '2026-11-01' AND '2026-11-30'
UNION ALL
SELECT '直接查（>= 且 <）', COUNT(*), SUM(amount) FROM orders
 WHERE paid_at >= '2026-11-01' AND paid_at < '2026-12-01';
```

```figure caption="實際執行結果：同一個月，三種算法三個數字" width="640"
<div style="font-family:var(--mono);font-size:14px;line-height:1.85;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD">$ mariadb shop -t &lt; report.sql</div>
<div style="display:grid;grid-template-columns:12em 5em 8em;color:#8FA3AD"><span>來源</span><span style="text-align:right">張數</span><span style="text-align:right">營收</span></div>
<div style="display:grid;grid-template-columns:12em 5em 8em;background:rgba(176,58,46,.28);border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;color:#fff"><span>月報（BETWEEN 日期）</span><span style="text-align:right">3,203</span><span style="text-align:right">5,299,040</span></div>
<div style="display:grid;grid-template-columns:12em 5em 8em;background:rgba(217,164,65,.22);border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;color:#fff"><span>日結加總</span><span style="text-align:right">3,303</span><span style="text-align:right">5,442,770</span></div>
<div style="display:grid;grid-template-columns:12em 5em 8em"><span>直接查（&gt;= 且 &lt;）</span><span style="text-align:right">3,304</span><span style="text-align:right">5,444,450</span></div>
<div style="margin-top:8px;color:#8FA3AD">月報少 101 張、145,410 元；日結少 1 張、1,680 元</div>
</div>
```

差額本身就是線索。11/30 當天剛好是 101 張、145,410 元，所以月報少的是**整個最後一天**；日結只少 1 張 1,680 元，正是 23:59:59.640 那一張。

## 坑一：BETWEEN 加上只寫日期，最後一天整天不見

`BETWEEN a AND b` 等於 `>= a AND <= b`，兩端都包含，這部分沒有問題。問題在 `'2026-11-30'` 這個字串：拿它和 `DATETIME` 欄位比較時，會被當成 `2026-11-30 00:00:00.000`。所以月報的條件實際上是「11/01 零點到 11/30 零點」，11/30 白天的訂單全部在範圍外。

單看一天會更明顯。下面四種寫法都查 11/30，同時用 `EXPLAIN` 看資料庫怎麼找資料：

```sql
SELECT 'BETWEEN 日期' AS 寫法, COUNT(*) AS 張數, SUM(amount) AS 營收 FROM orders WHERE paid_at BETWEEN '2026-11-30' AND '2026-11-30'
UNION ALL SELECT '到 23:59:59', COUNT(*), SUM(amount) FROM orders WHERE paid_at BETWEEN '2026-11-30 00:00:00' AND '2026-11-30 23:59:59'
UNION ALL SELECT 'DATE(paid_at) =', COUNT(*), SUM(amount) FROM orders WHERE DATE(paid_at) = '2026-11-30'
UNION ALL SELECT '>= 當天 且 < 隔天', COUNT(*), SUM(amount) FROM orders WHERE paid_at >= '2026-11-30' AND paid_at < '2026-12-01';
```

```figure caption="實際執行結果：同一天四種寫法；存取方式與預估列數取自各自的 EXPLAIN" width="720"
<div style="font-family:var(--sans);font-size:15px;color:#1B2B3A;background:#F7F5F0;border-radius:10px;padding:20px 22px">
<table style="width:100%;margin:0;border-collapse:collapse;font-family:var(--sans);line-height:1.4;font-variant-numeric:tabular-nums">
<thead><tr style="text-align:left;border-bottom:2px solid #1B2B3A">
<th style="padding:8px 6px">寫法</th><th style="padding:8px 6px;text-align:right">張數</th><th style="padding:8px 6px;text-align:right">營收</th><th style="padding:8px 6px">存取</th><th style="padding:8px 6px;text-align:right">預估列數</th></tr></thead>
<tbody>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(176,58,46,.10)"><td style="padding:8px 6px"><code>BETWEEN '11-30' AND '11-30'</code></td><td style="padding:8px 6px;text-align:right;color:#B03A2E;font-weight:700">0</td><td style="padding:8px 6px;text-align:right;color:#B03A2E;font-weight:700">—</td><td style="padding:8px 6px">range</td><td style="padding:8px 6px;text-align:right">1</td></tr>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(176,58,46,.10)"><td style="padding:8px 6px">到 <code>23:59:59</code></td><td style="padding:8px 6px;text-align:right;color:#B03A2E;font-weight:700">100</td><td style="padding:8px 6px;text-align:right;color:#B03A2E;font-weight:700">143,730</td><td style="padding:8px 6px">range</td><td style="padding:8px 6px;text-align:right">100</td></tr>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(217,164,65,.14)"><td style="padding:8px 6px"><code>DATE(paid_at) =</code></td><td style="padding:8px 6px;text-align:right">101</td><td style="padding:8px 6px;text-align:right">145,410</td><td style="padding:8px 6px;color:#9A6B12;font-weight:700">ALL（全表）</td><td style="padding:8px 6px;text-align:right;color:#9A6B12;font-weight:700">4,664</td></tr>
<tr style="background:rgba(47,127,120,.14)"><td style="padding:8px 6px;font-weight:700"><code>&gt;=</code> 當天 且 <code>&lt;</code> 隔天</td><td style="padding:8px 6px;text-align:right">101</td><td style="padding:8px 6px;text-align:right">145,410</td><td style="padding:8px 6px;color:#2F7F78;font-weight:700">range</td><td style="padding:8px 6px;text-align:right">101</td></tr>
</tbody></table>
<div style="margin-top:12px;font-size:13px;color:#5B6B73">「預估列數」是 EXPLAIN 的 rows 欄，是資料庫的估計值，不是實際讀取筆數。</div>
</div>
```

查單日時，`BETWEEN` 同一個日期兩次會得到 0 張，一眼就看得出錯。查整個月時只少最後一天，數字看起來「差不多」，反而最容易被放過。

順帶一提，日結表的 `biz_date` 是 `DATE` 欄位，上面「日結加總」那段用 `BETWEEN '2026-11-01' AND '2026-11-30'` 是對的。同樣的寫法，對 `DATE` 欄位沒事、對 `DATETIME` 欄位就漏，這也是它常常混進程式的原因。

## 坑二：寫到 23:59:59，漏掉最後一秒

日結批次比月報多想了一步，把結束時間寫成 `23:59:59`。但付款時間存到毫秒，`23:59:59.640` 比 `23:59:59.000` 大，還是在範圍外。這一張每天出現的機率不高，所以 11 月 30 天裡只有一天少 1 張，金額小到很容易被當成尾差。

改成 `23:59:59.999` 也不是好辦法：

- 欄位精度一變（例如之後改成 `DATETIME(6)`），條件就得跟著改。
- SQL Server 的 `datetime` 型別只精確到約 1/300 秒，官方文件寫明 `23:59:59.999` 會被進位成隔天 `00:00:00.000`，條件反而會把隔天零點整的資料算進來。這一點依微軟官方文件，沒有在本文環境執行。
- 寫入時的精度也會影響資料落在哪一天。在本文的 MariaDB 實際測試，把 `23:59:59.640` 寫進不帶小數的 `DATETIME` 欄位，存成 `23:59:59`（直接截掉）；MySQL 官方文件則寫明預設是四捨五入，同一筆會變成隔天 `00:00:00`。MySQL 的部分沒有在本文環境執行。

那 `DATE(paid_at) = '2026-11-30'` 呢？張數是對的，但從上面的 `EXPLAIN` 可以看到，對欄位套函式之後就用不到 `paid_at` 的索引，變成整張表掃一遍。示範資料只有 4,664 筆感覺不出來，訂單累積到幾百萬筆時，每天的日結和每次開報表都要多掃一次全表。

**修法：一律寫成「大於等於當天零點，而且小於隔天零點」。** 這種寫法叫半開區間，好處是：

- 不管欄位存到秒、毫秒還是微秒，都不會漏、不會重複
- 一天接一天、一個月接一個月剛好接得起來，前一段的結束就是下一段的開始
- 用得到索引

月報改成 `paid_at >= '2026-11-01' AND paid_at < '2026-12-01'`，就是上面第一張圖的第三列。

## 坑三：補跑時用「昨天」算日期，算成了別天

再來是 12/10 那一天。先看批次的紀錄檔與日結表：

```figure caption="實際執行結果：紀錄每一行都只寫「完成」或「失敗」，看不出算的是哪一天" width="720"
<div style="font-family:var(--mono);font-size:14px;line-height:1.85;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD">$ tail -4 daily_sales.log</div>
<div>2026-12-10 00:30:00 日結完成</div>
<div style="background:rgba(176,58,46,.28);border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;color:#fff">2026-12-11 00:30:00 日結失敗：SQLSTATE[HY000] [2002] Connection refused</div>
<div>2026-12-12 00:30:00 日結完成</div>
<div style="background:rgba(217,164,65,.22);border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;color:#fff">2026-12-12 09:10:00 日結完成</div>
<div style="color:#8FA3AD;margin-top:10px">$ mariadb shop -t -e "SELECT * FROM daily_sales WHERE biz_date &gt;= '2026-12-08'"</div>
<div style="display:grid;grid-template-columns:7.5em 7.5em 6.5em auto;color:#8FA3AD"><span>biz_date</span><span style="text-align:right">order_count</span><span style="text-align:right">revenue</span><span style="padding-left:1.5em">computed_at</span></div>
<div style="display:grid;grid-template-columns:7.5em 7.5em 6.5em auto"><span>2026-12-08</span><span style="text-align:right">123</span><span style="text-align:right">208,530</span><span style="padding-left:1.5em">2026-12-09 00:30:00</span></div>
<div style="display:grid;grid-template-columns:7.5em 7.5em 6.5em auto"><span>2026-12-09</span><span style="text-align:right">113</span><span style="text-align:right">188,620</span><span style="padding-left:1.5em">2026-12-10 00:30:00</span></div>
<div style="display:grid;grid-template-columns:7.5em 7.5em 6.5em auto;background:rgba(217,164,65,.22);border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;color:#fff"><span>2026-12-11</span><span style="text-align:right">111</span><span style="text-align:right">180,320</span><span style="padding-left:1.5em">2026-12-12 09:10:00</span></div>
<div style="margin-top:8px;color:#8FA3AD">（沒有 2026-12-10 這一列）</div>
</div>
```

批次裡「要算哪一天」是這一行決定的：

```php
$day = date('Y-m-d', strtotime('yesterday'));
```

它算的是「執行當下的昨天」。排程準時在 00:30 跑，這個假設永遠成立；一旦失敗後隔一天才重跑，「昨天」就不是原本要算的那天了：

```mermaid caption="失敗那一晚該算 12/10；隔一天才重跑時，「昨天」已經變成 12/11"
flowchart TB
    A["12/11（五）00:30 排程<br/>昨天 = 12/10"] -->|連不上資料庫| B["失敗<br/>12/10 沒有算"]
    C["12/12（六）00:30 排程<br/>昨天 = 12/11"] --> D["12/11 寫入"]
    E["12/12（六）09:10 手動重跑<br/>昨天 = 12/11"] --> F["12/11 再寫一次<br/>紀錄顯示「日結完成」"]
    B -.-> G["12/10 一直沒有人算"]
    F -.-> G
```

這裡有兩個問題疊在一起：

- **批次不能指定日期。** 想補 12/10，只能等到 12/11 才跑，或去改主機時間。實務上常見的「補救」是暫時改程式、把日期寫死再跑一次，改完忘記改回來，又是另一個事故。
- **紀錄沒寫算的是哪一天。** 09:10 那一行「日結完成」是真的完成了，只是完成的是 12/11。紀錄沒寫日期，看的人只能假設它補到了 12/10。

另外，原本用 `REPLACE INTO` 寫入，重跑同一天會覆蓋、不會累加，所以 12/11 被算兩次並沒有變成兩倍。如果寫入是「加上去」而不是「覆蓋」，重跑就會讓金額重複，這部分可以參考[批次重跑那篇](https://hn83320589.github.io/wenda-studio/blog/batch-safe-rerun/)。

## 修正：日期由參數決定，程式自己會對帳

修正後的批次做四件事：

1. **要算哪一天由參數決定。** 不給參數時才預設「昨天」，而且「現在」只在啟動時取一次，時區寫死在程式裡，不靠主機設定（時區的坑可以參考[搬到雲端主機那篇](https://hn83320589.github.io/wenda-studio/blog/timezone-after-deploy/)）。
2. **日期範圍一律用半開區間。** 當天 00:00 起、隔天 00:00 前。
3. **可以補跑一段期間，重跑結果不變。** 用 upsert 覆蓋同一天，紀錄每一行都寫清楚算的是哪一天、幾張、多少錢。
4. **可以只檢查不寫入。** 拿日結表和訂單表逐日比，缺的、對不上的列出來，有問題就用結束代碼 1 回報，讓排程或監控知道。

```php
<?php
// 修正後的日結批次
// 用法：php daily_sales.php                              算昨天（台北時間）
//       php daily_sales.php --date=2026-12-10            算指定的一天
//       php daily_sales.php --from=2026-11-01 --to=2026-12-11          補跑一段期間
//       php daily_sales.php --check --from=2026-11-01 --to=2026-12-11  只檢查，不寫入
$tz = new DateTimeZone('Asia/Taipei');                    // 營業日的時區寫死在程式裡，不靠主機設定
$opt = getopt('', ['date:', 'from:', 'to:', 'check']);
$now = new DateTimeImmutable('now', $tz);                 // 「現在」只取一次
$parse = function (string $s) use ($tz): DateTimeImmutable {
    $d = DateTimeImmutable::createFromFormat('!Y-m-d', $s, $tz);
    if (!$d || $d->format('Y-m-d') !== $s) { fwrite(STDERR, "日期格式錯誤：$s\n"); exit(2); }
    return $d;
};
if (isset($opt['from'], $opt['to'])) {
    [$from, $to] = [$parse($opt['from']), $parse($opt['to'])];
} else {
    $from = $to = isset($opt['date']) ? $parse($opt['date']) : $now->setTime(0, 0)->modify('-1 day');
}
if ($from > $to || $to >= $now->setTime(0, 0)) {          // 今天還沒過完，不算
    fwrite(STDERR, "日期範圍不合理：{$from->format('Y-m-d')} ~ {$to->format('Y-m-d')}\n"); exit(2);
}

$pdo = new PDO('mysql:host=localhost;dbname=shop;charset=utf8mb4', 'root', '', [
    PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION, PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC]);
$sum = $pdo->prepare("SELECT COUNT(*) AS n, COALESCE(SUM(amount), 0) AS revenue FROM orders
                      WHERE paid_at >= :start AND paid_at < :end");   // 當天 00:00 起、隔天 00:00 前
$saved = $pdo->prepare("SELECT order_count AS n, revenue FROM daily_sales WHERE biz_date = ?");
$save = $pdo->prepare("INSERT INTO daily_sales VALUES (:d, :n, :revenue, :at)
                       ON DUPLICATE KEY UPDATE order_count = VALUES(order_count),
                       revenue = VALUES(revenue), computed_at = VALUES(computed_at)");
$log = fopen(__DIR__ . '/daily_sales.log', 'a');
$bad = 0;
for ($d = $from; $d <= $to; $d = $d->modify('+1 day')) {
    $sum->execute([':start' => $d->format('Y-m-d 00:00:00'), ':end' => $d->modify('+1 day')->format('Y-m-d 00:00:00')]);
    $live = $sum->fetch();
    $day = $d->format('Y-m-d');
    if (isset($opt['check'])) {
        $saved->execute([$day]);
        $old = $saved->fetch();
        if (!$old) { echo "$day  缺少（訂單表有 {$live['n']} 張）\n"; $bad++; }
        elseif ($old['n'] != $live['n'] || $old['revenue'] != $live['revenue']) {
            printf("%s  不一致：日結 %d 張 %s 元，訂單表 %d 張 %s 元\n", $day, $old['n'],
                   number_format($old['revenue']), $live['n'], number_format($live['revenue']));
            $bad++;
        }
        continue;
    }
    $save->execute([':d' => $day, ':n' => $live['n'], ':revenue' => $live['revenue'], ':at' => $now->format('Y-m-d H:i:s')]);
    $line = sprintf("%s 日結 %s 完成：%d 張，%s 元\n", $now->format('Y-m-d H:i:s'), $day, $live['n'], number_format($live['revenue']));
    fwrite($log, $line);
    echo $line;
}
if (isset($opt['check'])) {
    $days = $from->diff($to)->days + 1;
    echo "檢查 {$days} 天，", $bad ? "{$bad} 天有問題" : "全部相符", "\n";
    exit($bad ? 1 : 0);
}
```

幾個細節：

- `createFromFormat('!Y-m-d', ...)` 之後再比對一次格式化結果，是為了擋掉 `2026-11-31` 這種日期。PHP 會把它默默轉成 12/01，不比對的話，打錯一個數字就會算到別天。
- 「今天」與未來的日期一律拒絕。當天還沒過完就算，會寫進一個不完整的數字，而且看起來跟正常的一樣。
- 這裡的營業日是從零點開始。如果營業到凌晨 2 點、要把凌晨的訂單算進前一天，只要把 `:start` 和 `:end` 各往後推 2 小時，其他不用動（依寫法推論，本文沒有示範）。

先用新批次的檢查模式掃過 11/01 到 12/11，再補跑整段期間，最後再檢查一次：

```figure caption="實際執行結果：先檢查找出兩天有問題，補跑整段期間後再檢查一次（補跑輸出為節錄）" width="720"
<div style="font-family:var(--mono);font-size:14px;line-height:1.85;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD">$ php daily_sales.php --check --from=2026-11-01 --to=2026-12-11</div>
<div style="background:rgba(217,164,65,.22);border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;color:#fff">2026-11-30&nbsp;&nbsp;不一致：日結 100 張 143,730 元，訂單表 101 張 145,410 元</div>
<div style="background:rgba(176,58,46,.28);border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;color:#fff">2026-12-10&nbsp;&nbsp;缺少（訂單表有 129 張）</div>
<div>檢查 41 天，2 天有問題&nbsp;&nbsp;<span style="color:#8FA3AD">（結束代碼 1）</span></div>
<div style="color:#8FA3AD;margin-top:10px">$ php daily_sales.php --from=2026-11-01 --to=2026-12-11</div>
<div>2026-12-12 09:35:00 日結 2026-11-01 完成：94 張，151,420 元</div>
<div style="color:#8FA3AD">…</div>
<div>2026-12-12 09:35:00 日結 2026-11-30 完成：101 張，145,410 元</div>
<div style="color:#8FA3AD">…</div>
<div>2026-12-12 09:35:00 日結 2026-12-10 完成：129 張，220,150 元</div>
<div>2026-12-12 09:35:00 日結 2026-12-11 完成：111 張，180,320 元</div>
<div style="color:#8FA3AD;margin-top:10px">$ php daily_sales.php --check --from=2026-11-01 --to=2026-12-11</div>
<div style="background:rgba(47,127,120,.30);border-left:3px solid #2F7F78;margin:0 -12px;padding:0 9px;color:#fff">檢查 41 天，全部相符&nbsp;&nbsp;<span style="color:#C9D6DB">（結束代碼 0）</span></div>
</div>
```

檢查模式一次找出兩種問題：11/30 是「算了但少算」，12/10 是「根本沒算」。補跑之後，日結加總變成 3,304 張、5,444,450 元，和直接查訂單表一致。

11/30 那 1 張差了 12 天才被發現，是因為原本沒有任何東西會去比對。所以檢查模式不只用在出事之後：

```mermaid caption="修正後的日結：日期由參數決定、範圍用半開區間；每天跑完再回頭檢查最近幾天"
flowchart TB
    A["排程 00:30 執行<br/>不帶參數 = 昨天"] --> C
    B["手動補跑<br/>--date 或 --from --to"] --> C
    C["每一天：當天 00:00 起<br/>隔天 00:00 前"] --> D["upsert 寫入日結表<br/>重跑結果不變"]
    D --> E["紀錄寫明算的是<br/>哪一天、幾張、多少錢"]
    E --> F["--check 檢查最近 7 天"]
    F -->|結束代碼 1| G["通知負責人<br/>用 --from --to 補跑"]
```

建議每天日結跑完後，接著用 `--check` 檢查最近 7 天。退款、金流晚到的回呼這類「批次跑完之後才變動」的資料，也會在這一步被抓出來。這個排程組合與通知本文沒有實作，只有檢查模式本身實際執行過。

## 學到什麼

- **對不上時，先把幾種算法放在一起比。** 差額剛好等於某一天、某一筆，原因通常就藏在那裡。
- **日期範圍用「大於等於起點、小於終點」。** `BETWEEN` 只寫日期會漏掉最後一天，寫到 `23:59:59` 會漏掉最後一秒，對欄位套 `DATE()` 用不到索引。
- **批次要算哪一天，由參數決定，不讓「現在」決定。** 預設值可以是昨天，但一定要能指定日期、能補跑一段期間。
- **紀錄寫清楚「做了什麼」，不只寫「成功」。** 一行「日結 2026-12-11 完成」，就能讓人一眼看出 12/10 沒補到。
- **讓批次自己會對帳。** 日結是從訂單表算出來的，隨時可以拿回去比；比對不花多少時間，卻能把「差了 12 天才發現」縮短成隔天就知道。

如果你的報表也有「每個地方查出來的數字都差一點」，或排程失敗後不確定補跑有沒有補對，問達工作室可以先把幾種算法放在一起比出差在哪一天、哪一筆，再把批次改成能指定日期補跑、每天自己對帳的寫法。

> 本文的資料表與示範資料、原本與修正後的日結批次、月報與四種寫法的 SQL、`EXPLAIN`，都在 Ubuntu 24.04 沙盒（PHP 8.3.6、MariaDB 10.11.14，PHP、MariaDB 與主機時區都設為台北時間）上實際執行過，文中的輸出與實際輸出相同；三張終端機結果圖與對照表是把實際輸出重排成圖片並加上千分位，數字未更動。「每天 00:30 執行」是用 `faketime` 依序設定程式時間模擬，12/11 的失敗是把資料庫位址指到連不上的位置模擬。MariaDB 寫入不帶小數的 `DATETIME` 時截掉小數，有實際執行；MySQL 的四捨五入與 SQL Server `datetime` 的進位依官方文件，沒有在本文環境執行；營業日跨過零點的寫法是依寫法推論；「每天檢查最近 7 天」的排程與通知沒有實作。
