---
title: 篩「已付款」再搜電話 0912，列表卻冒出已取消的單；搜「Ken's」直接查無資料：後台搜尋條件別再用字串拼 SQL
date: 2026-12-23
category: 開發實作
summary: 後台訂單列表的搜尋條件一個一個加上去，每加一個就多一行字串串接。結果篩了已付款再搜電話，列表照樣出現已取消的單；客戶名稱有撇號就整頁查無資料；依金額排序一頁頁翻，有 590 張訂單從沒出現。這篇用一個示範情境，把條件改成查詢條件物件、參數化查詢、排序欄位白名單與每頁上限，再用 32 種條件組合的測試確認每一種都對。文中 PHP 與 SQL 都在 MariaDB 實際執行過。
---

客服在同一週回報了三件事：

1. 篩選「已付款」，再用電話 `0912` 搜尋，列表顯示 538 筆，第一頁 20 筆裡卻有已取消 2 張、待付款 4 張、已出貨 4 張。
2. 企業客戶「Ken's Bakery」打電話來問訂單，用名稱搜「Ken's」，畫面顯示「查無資料」，但這個客戶明明每個月都有下單。
3. 會計要核對大額訂單，把已付款訂單依金額排序，一頁一頁翻、複製到 Excel，結果同一張單出現兩次，有些單又找不到。

三件事都出在同一段程式：後台訂單列表的搜尋條件。這個列表一開始只有「狀態」一個篩選，後來陸續加了日期、門市、關鍵字、排序、每頁筆數，每加一個條件，就多一行 `$where .= ...`。

這篇先把三件事在測試環境重現，找出原因，再改成「查詢條件物件＋參數化查詢＋排序白名單＋每頁上限」的寫法，最後用一支測試把 32 種條件組合全部跑過一遍。

以下的系統名稱、客戶名稱、電話與時間都是虛構的示範情境。文中的 PHP 與 SQL 都在 Ubuntu 24.04、PHP 8.3.6、MariaDB 10.11.14 實際執行過，輸出與文中相同。

## 示範環境

訂單表有門市、客戶名稱、電話、狀態、金額與建立時間，並針對「狀態＋時間」「門市＋時間」建了兩個索引：

```sql
CREATE TABLE orders (
  id INT AUTO_INCREMENT PRIMARY KEY,
  order_no VARCHAR(20) NOT NULL,
  store_id INT NOT NULL,
  customer_name VARCHAR(50) NOT NULL,
  customer_phone VARCHAR(20) NOT NULL,
  status VARCHAR(10) NOT NULL,          -- pending / paid / shipped / cancelled
  total INT NOT NULL,
  created_at DATETIME NOT NULL,
  KEY ix_status_created (status, created_at),
  KEY ix_store_created (store_id, created_at)
);
```

示範資料是 2026/01/01 到 12/15 的 50,000 張訂單，用固定的亂數種子產生：5 家門市，已付款約 45%、已出貨 35%、待付款與已取消各 10%；金額是 30 到 3,000 元、以 10 元為單位；約 1% 的訂單是三家企業客戶，名稱裡有撇號（例如 `Ken's Bakery`）。

原本的列表程式：

```php
<?php
// 原本的後台訂單列表：每加一個條件就多一行字串串接
function listOrdersOld(PDO $pdo, array $q): array {
    $where = " WHERE 1=1";
    if (!empty($q['status']))  $where .= " AND status = '{$q['status']}'";
    if (!empty($q['from']))    $where .= " AND created_at >= '{$q['from']}'";
    if (!empty($q['to']))      $where .= " AND created_at < '{$q['to']}' + INTERVAL 1 DAY";
    if (!empty($q['store']))   $where .= " AND store_id = {$q['store']}";
    // 後來加的：關鍵字可以查姓名或電話
    if (!empty($q['keyword'])) $where .= " AND customer_name LIKE '%{$q['keyword']}%'"
                                       . " OR customer_phone LIKE '%{$q['keyword']}%'";
    $sort    = $q['sort'] ?? 'created_at';
    $dir     = $q['dir'] ?? 'desc';
    $perPage = (int)($q['per_page'] ?? 20);
    $page    = max(1, (int)($q['page'] ?? 1));
    try {
        $total = (int)$pdo->query("SELECT COUNT(*) FROM orders" . $where)->fetchColumn();
        $rows  = $pdo->query("SELECT id, order_no, store_id, customer_name, customer_phone, status, total, created_at
                              FROM orders" . $where . " ORDER BY $sort $dir"
                              . " LIMIT $perPage OFFSET " . (($page - 1) * $perPage))->fetchAll();
        return ['total' => $total, 'rows' => $rows];
    } catch (PDOException $e) {
        error_log($e->getMessage());
        return ['total' => 0, 'rows' => []];   // 畫面顯示「查無資料」
    }
}
```

`$q` 就是網址上的參數（`$_GET`），例如 `status=paid`、`keyword=0912`、`sort=total`、`dir=desc`。

## 先重現三件事

用一支小程式，把客服回報的三個操作照做一次，再直接查資料庫，對照真正應該有幾筆：

```php
<?php
// 用舊版程式重現客服回報的三件事
require 'db.php'; require 'old.php';
$pdo = db();
$label = ['pending' => '待付款', 'paid' => '已付款', 'shipped' => '已出貨', 'cancelled' => '已取消'];

$r = listOrdersOld($pdo, ['status' => 'paid', 'keyword' => '0912']);
$by = array_count_values(array_column($r['rows'], 'status'));
echo "1) 已付款＋關鍵字 0912：共 " . number_format($r['total']) . " 筆，第一頁 "
   . implode('、', array_map(fn($k) => "{$label[$k]} {$by[$k]}", array_keys($by))) . "\n";

$r = listOrdersOld($pdo, ['keyword' => "Ken's"]);
echo "2) 關鍵字 Ken's：共 {$r['total']} 筆\n";

$seen = [];
for ($p = 1; ; $p++) {                                  // 一頁一頁翻到沒有資料為止
    $r = listOrdersOld($pdo, ['status' => 'paid', 'sort' => 'total', 'dir' => 'desc', 'per_page' => 100, 'page' => $p]);
    if (!$r['rows']) break;
    foreach ($r['rows'] as $row) $seen[] = $row['id'];
}
echo "3) 已付款依金額排序，翻完 " . ($p - 1) . " 頁：拿到 " . number_format(count($seen))
   . " 筆，不同的訂單只有 " . number_format(count(array_unique($seen))) . " 張\n";

echo "對照：已付款且姓名或電話含 0912 的訂單 "
   . $pdo->query("SELECT COUNT(*) FROM orders WHERE status = 'paid'
                  AND (customer_name LIKE '%0912%' OR customer_phone LIKE '%0912%')")->fetchColumn()
   . " 筆；姓名含 Ken's 的 "
   . $pdo->query("SELECT COUNT(*) FROM orders WHERE customer_name LIKE '%Ken''s%'")->fetchColumn()
   . " 筆；已付款 " . number_format($pdo->query("SELECT COUNT(*) FROM orders WHERE status = 'paid'")->fetchColumn()) . " 筆\n";
```

```figure caption="實際執行結果：三件事都重現了；第二行是 error_log 寫出的錯誤，畫面上只看得到「查無資料」" width="760"
<div style="font-family:var(--mono);font-size:13.5px;line-height:1.8;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere">
<div style="color:#8FA3AD">$ php repro.php</div>
<div style="background:rgba(176,58,46,.28);border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;color:#fff">1) 已付款＋關鍵字 0912：共 538 筆，第一頁 已出貨 4、已付款 10、已取消 2、待付款 4</div>
<div style="color:#E3A39B">SQLSTATE[42000]: Syntax error or access violation: 1064 You have an error in your SQL syntax; check the manual that corresponds to your MariaDB server version for the right syntax to use near 's%' OR customer_phone LIKE '%Ken's%'' at line 1</div>
<div style="background:rgba(176,58,46,.28);border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;color:#fff">2) 關鍵字 Ken's：共 0 筆</div>
<div style="background:rgba(217,164,65,.22);border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;color:#fff">3) 已付款依金額排序，翻完 224 頁：拿到 22,378 筆，不同的訂單只有 21,788 張</div>
<div style="color:#8FA3AD">對照：已付款且姓名或電話含 0912 的訂單 244 筆；姓名含 Ken's 的 176 筆；已付款 22,378 筆</div>
</div>
```

三個數字都對不上：

- 第一件：應該是 244 筆，畫面是 538 筆，而且混了別的狀態。
- 第二件：應該是 176 筆，畫面是 0 筆，錯誤只寫在 log 裡。
- 第三件：翻了 224 頁、總共拿到 22,378 筆，筆數完全正確，但不同的訂單只有 21,788 張：有 590 張從頭到尾沒出現過，另外有訂單出現了不只一次。

## 原因一：OR 沒有括號，前面的條件全部失效

篩「已付款」加關鍵字 `0912` 時，舊程式組出來的條件是：

```figure caption="舊程式組出來的 WHERE：AND 比 OR 先結合，電話符合的訂單不管其他條件都會被查出來" width="760"
<div style="font-family:var(--sans);font-size:15px;color:#1B2B3A;background:#F7F5F0;border-radius:10px;padding:20px 22px">
<div style="font-family:var(--mono);font-size:14px;background:#fff;border:1px solid #D9D4C7;border-radius:6px;padding:12px 14px;line-height:1.7;overflow-wrap:anywhere">WHERE 1=1 AND status = 'paid' AND customer_name LIKE '%0912%' OR customer_phone LIKE '%0912%'</div>
<div style="margin:16px 0 6px;font-weight:700">資料庫實際的解讀</div>
<div style="font-family:var(--mono);font-size:14px;line-height:1.7;overflow-wrap:anywhere"><span style="background:rgba(217,164,65,.25);padding:2px 4px;border-radius:3px">( 1=1 AND status = 'paid' AND customer_name LIKE '%0912%' )</span> <b style="color:#B03A2E">OR</b> <span style="background:rgba(176,58,46,.15);padding:2px 4px;border-radius:3px">customer_phone LIKE '%0912%'</span></div>
<div style="margin:16px 0 6px;font-weight:700">本來想要的</div>
<div style="font-family:var(--mono);font-size:14px;line-height:1.7;overflow-wrap:anywhere">1=1 AND status = 'paid' AND <span style="background:rgba(47,127,120,.18);padding:2px 4px;border-radius:3px">( customer_name LIKE '%0912%' OR customer_phone LIKE '%0912%' )</span></div>
<div style="margin-top:14px;font-size:13.5px;color:#5A6B73">名字不會含 0912，所以左邊永遠不成立；右邊只看電話。結果是「全部電話含 0912 的訂單」，不管狀態、日期、門市。</div>
</div>
```

SQL 裡 `AND` 比 `OR` 先結合，就像乘法比加法先算。關鍵字這行是後來加的，寫的人當時測試只搜關鍵字、沒有搭配別的條件，所以沒發現。這也解釋了一個奇怪的現象：只要有關鍵字 `0912`，不論再加什麼篩選，總數永遠是 538 筆，正好是全部電話含 0912 的訂單數。

## 原因二：值直接拼進字串，撇號和 % 都會變成 SQL

`Ken's` 拼進字串後變成 `LIKE '%Ken's%'`，撇號提早把字串關掉，後面的 `s%'` 成了語法錯誤。程式把例外接住、寫進 log、回傳空陣列，畫面就顯示「查無資料」。使用者以為真的沒有這個客戶的訂單，不會想到要回報錯誤。

同一個洞還有兩種表現：

- **`%` 和 `_` 在 `LIKE` 裡是萬用字元。** 有人搜 `100%`，舊程式組成 `LIKE '%100%%'`，等於「含 100」，查出 291 筆電話裡有 100 的訂單；實際上沒有任何名稱或電話含「100%」這四個字。
- **網址上打什麼，SQL 就多什麼。** 把網址改成 `status=paid&store=3 OR 1=1`，條件變成 `... AND store_id = 3 OR 1=1`，已付款與門市的篩選全部失效，查出 50,000 筆。這就是 SQL injection（SQL 注入）：輸入的內容被當成 SQL 的一部分執行。後台列表通常要登入才看得到，但登入的人不一定都是可信任的，帳號也可能外流。

## 原因三：排序與每頁筆數照單全收

排序是比較容易被忽略的地方。`ORDER BY` 後面接的是欄位名稱，不能用參數（`?`）代入，所以很多程式直接把網址上的 `sort` 拼進去。Laravel 的官方文件也特別警告：PDO 不支援綁定欄位名稱，所以不要讓使用者的輸入決定查詢用到的欄位名稱，包含 order by 的欄位。

舊程式在示範環境實際跑出來的情況，和改版後的對照放在後面的表裡。這裡先看三個現象：

- `sort=customer_phone` 可以依畫面上沒有的欄位排序；`sort=LENGTH(customer_name)` 這種運算式也照樣執行。能放運算式，就能用排序結果一點一點推出其他欄位的內容。
- `sort=totl` 打錯字，SQL 錯誤，畫面又是「查無資料」。
- `sort=total` 本身沒有錯，但金額以 10 元為單位，很多訂單金額相同。只寫 `ORDER BY total DESC`，金額相同的訂單之間沒有固定順序，每一頁各自排序時，同一張單可能在第 3 頁和第 4 頁都出現，另一張則兩頁都沒有。這就是第三件事裡 590 張不見的原因（分頁順序不穩定的細節，在〈[匯出 3,000 筆訂單，筆數完全對，會計卻找到 61 張重複、61 張不見](https://hn83320589.github.io/wenda-studio/blog/offset-pagination-export/)〉有完整說明）。

每頁筆數也一樣。網址改成 `per_page=50000`，舊程式就一次把 50,000 筆讀進來、組成表格：

```figure caption="實際執行結果：每頁筆數沒有上限時，一次請求讀進 50,000 筆；每種情況都是新開程式各跑一次" width="720"
<div style="font-family:var(--mono);font-size:13.5px;line-height:1.85;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD">$ php perf.php old 20; php perf.php old 50000; php perf.php new 50000</div>
<div style="white-space:pre">old per_page=20     →     20 筆，0.04 秒，PHP 記憶體高峰 +0.03 MB，表格 HTML 2.8 KB</div>
<div style="white-space:pre;background:rgba(176,58,46,.28);border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;color:#fff">old per_page=50000  → 50,000 筆，0.22 秒，PHP 記憶體高峰 +37.26 MB，表格 HTML 7,000.6 KB</div>
<div style="white-space:pre;color:#9FD3C7">new per_page=50000  →     20 筆，0.04 秒，PHP 記憶體高峰 +0.05 MB，表格 HTML 2.8 KB</div>
</div>
```

在只有一張表、資料庫在本機的示範環境，0.22 秒看起來不嚴重；但記憶體和 HTML 大小會跟著筆數一起長，7 MB 的表格瀏覽器也要算很久。實際系統的查詢常常還要 JOIN 其他表，資料量也會一年一年變多。每頁筆數沒有上限，等於任何人改個網址就能讓主機做一次「全部匯出」。

## 改法：把條件集中到一個「查詢條件物件」

改法的核心是：**網址參數只在一個地方被讀取和檢查，之後的程式只拿已經檢查過、型別正確的值。**

```mermaid caption="新的列表查詢：參數先經過條件物件，組 SQL 的地方只看得到檢查過的值"
flowchart TB
    A["網址參數<br/>status、from、to、store、keyword<br/>sort、dir、per_page、page"] --> B["OrderSearch::fromRequest<br/>逐一檢查、轉型別"]
    B -->|不合法| C["記到 ignored<br/>改用預設值"]
    B -->|合法| D["buildWhere<br/>每個條件一段 SQL＋參數<br/>條件之間一律 AND<br/>OR 包在括號裡"]
    D --> E["ORDER BY 白名單欄位<br/>再加 id 固定順序"]
    E --> F["LIMIT 只能是 20、50、100"]
    F --> G["prepare＋execute"]
    C --> H["顯示列表<br/>有被忽略的條件就提示"]
    G --> H
```

條件物件：

```php
<?php
// 查詢條件物件：網址參數只在這裡被讀取、檢查、轉成正確的型別
final class OrderSearch
{
    public const STATUSES = ['pending', 'paid', 'shipped', 'cancelled'];
    public const SORTS = [                 // 網址上的名稱 => 實際的 SQL 欄位
        'created'  => 'created_at',
        'total'    => 'total',
        'order_no' => 'order_no',
    ];
    public const PER_PAGE = [20, 50, 100];

    public ?string $status  = null;
    public ?string $from    = null;        // Y-m-d，含當天
    public ?string $to      = null;        // Y-m-d，含當天
    public ?int    $store   = null;
    public ?string $keyword = null;
    public string  $sort    = 'created';
    public string  $dir     = 'desc';
    public int     $perPage = 20;
    public int     $page    = 1;
    public array   $ignored = [];          // 不接受的參數，列表上方提示使用者

    public static function fromRequest(array $q): self
    {
        $s = new self();
        $s->status  = $s->pick($q, 'status', fn($v) => in_array($v, self::STATUSES, true) ? $v : null);
        $s->from    = $s->pick($q, 'from', [self::class, 'date']);
        $s->to      = $s->pick($q, 'to', [self::class, 'date']);
        $s->store   = $s->pick($q, 'store', fn($v) => ctype_digit($v) && (int)$v > 0 ? (int)$v : null);
        $s->keyword = $s->pick($q, 'keyword', fn($v) => ($t = mb_substr(trim($v), 0, 50)) !== '' ? $t : null);
        $s->sort    = $s->pick($q, 'sort', fn($v) => isset(self::SORTS[$v]) ? $v : null) ?? 'created';
        $s->dir     = $s->pick($q, 'dir', fn($v) => in_array($v, ['asc', 'desc'], true) ? $v : null) ?? 'desc';
        $s->perPage = $s->pick($q, 'per_page', fn($v) => ctype_digit($v) && in_array((int)$v, self::PER_PAGE, true) ? (int)$v : null) ?? 20;
        $s->page    = $s->pick($q, 'page', fn($v) => ctype_digit($v) && (int)$v > 0 ? (int)$v : null) ?? 1;
        return $s;
    }

    private function pick(array $q, string $name, callable $parse): mixed
    {
        if (!isset($q[$name]) || $q[$name] === '') return null;     // 沒給：不篩選
        $value = is_string($q[$name]) ? $parse($q[$name]) : null;
        if ($value === null) $this->ignored[] = $name;              // 給了但不合法：記下來
        return $value;
    }

    private static function date(string $v): ?string
    {
        $d = DateTime::createFromFormat('!Y-m-d', $v);
        return $d && $d->format('Y-m-d') === $v ? $v : null;        // 擋掉 2026-02-30 這種日期
    }
}
```

幾個設計上的選擇：

- **排序用「名稱對欄位」的對照表。** 網址上是 `sort=created`，SQL 裡是 `created_at`。對照表以外的值一律不接受，網址上的字永遠不會直接進 SQL；之後欄位改名，也只要改對照表，舊的書籤網址照樣能用。
- **不合法的參數不報錯，改用預設值並記下來。** 後台使用者常常存書籤、轉貼網址，舊網址裡的參數可能已經不支援。整頁報錯對使用者沒有幫助；悄悄忽略又會讓人誤以為篩選有套用。所以記在 `ignored`，讓列表上方可以顯示「以下條件沒有套用：排序方式」（畫面的部分本文沒有實作）。
- **日期要真的存在。** `2026-02-30` 在舊程式會直接丟給資料庫；示範環境實際查詢的結果和「從 3/1 開始」一樣，而且沒有任何警告。使用者不會知道自己打錯日期。
- **關鍵字的 `"0"` 也是合法的值。** 判斷「有沒有給」時，用 `!== ''`，不要用 `empty()` 或 `?:`：PHP 會把字串 `"0"` 當成 false。

組 SQL 的部分：

```php
<?php
require_once 'OrderSearch.php';

// 每個條件產生一段 SQL 和它的參數；條件之間一律用 AND 接
function buildWhere(OrderSearch $s): array
{
    $conds = []; $params = [];
    if ($s->status !== null) { $conds[] = 'status = ?';                     $params[] = $s->status; }
    if ($s->from !== null)   { $conds[] = 'created_at >= ?';                $params[] = $s->from; }
    if ($s->to !== null)     { $conds[] = 'created_at < ? + INTERVAL 1 DAY'; $params[] = $s->to; }
    if ($s->store !== null)  { $conds[] = 'store_id = ?';                   $params[] = $s->store; }
    if ($s->keyword !== null) {
        $like = '%' . addcslashes($s->keyword, '%_\\') . '%';        // 使用者打的 % 和 _ 當成一般字元
        $conds[] = '(customer_name LIKE ? OR customer_phone LIKE ?)';  // OR 一定要包在括號裡
        array_push($params, $like, $like);
    }
    return [$conds ? ' WHERE ' . implode(' AND ', $conds) : '', $params];
}

function listOrders(PDO $pdo, OrderSearch $s): array
{
    [$where, $params] = buildWhere($s);
    $column = OrderSearch::SORTS[$s->sort];           // 只會是白名單裡的欄位
    $dir    = $s->dir === 'asc' ? 'ASC' : 'DESC';
    $offset = ($s->page - 1) * $s->perPage;

    $count = $pdo->prepare('SELECT COUNT(*) FROM orders' . $where);
    $count->execute($params);
    $rows = $pdo->prepare('SELECT id, order_no, store_id, customer_name, customer_phone, status, total, created_at
                           FROM orders' . $where
                         . " ORDER BY $column $dir, id $dir"          // 加上 id，同值時順序固定
                         . " LIMIT {$s->perPage} OFFSET $offset");
    $rows->execute($params);
    return ['total' => (int)$count->fetchColumn(), 'rows' => $rows->fetchAll(), 'ignored' => $s->ignored];
}
```

這裡還是有字串串接，但接進 SQL 的只有三種東西：程式裡寫死的 SQL 片段、白名單對照出來的欄位名稱、已經轉成整數的頁碼與筆數。使用者輸入的值全部走 `?` 參數。

每個條件自成一段、用 `AND` 接起來，有 `OR` 的那段自己包括號。這樣之後不管加幾個條件，都不會互相影響。

## 驗證：32 種條件組合全部跑一遍

改完之後只測「客服回報的那三個情況」是不夠的。舊程式的 OR 問題，就是因為當初只測了關鍵字單獨使用。

這支測試把四種篩選的有無與幾個代表值全部組合起來：狀態（不篩、已付款）× 日期（不篩、12/01～12/15）× 門市（不篩、3 號店）× 關鍵字（不篩、`0912`、`Ken's`、`100%`），共 32 種。每一種都拿資料庫查出來的結果，和「把 50,000 筆全部讀進 PHP、用最直白的方式篩選」得到的答案比對：總筆數要相同，第一頁的每一筆也都要符合條件。

```php
<?php
// 條件組合測試：每一種組合都拿資料庫的結果，和「把全部資料讀進來用 PHP 篩」的答案比對
require 'db.php'; require 'old.php'; require 'new.php';
$pdo = db();
$all = $pdo->query('SELECT * FROM orders')->fetchAll();

function expected(array $all, array $q): array {
    $toNext = isset($q['to']) ? date('Y-m-d', strtotime($q['to'] . ' +1 day')) : null;
    return array_values(array_filter($all, fn($r) =>
        (!isset($q['status'])  || $r['status'] === $q['status']) &&
        (!isset($q['from'])    || $r['created_at'] >= $q['from']) &&
        (!isset($q['to'])      || $r['created_at'] < $toNext) &&
        (!isset($q['store'])   || $r['store_id'] == $q['store']) &&
        (!isset($q['keyword']) || str_contains($r['customer_name'], $q['keyword'])
                               || str_contains($r['customer_phone'], $q['keyword']))));
}

$count = ['old' => [0, 0, 0], 'new' => [0, 0, 0]];       // 正確、內容錯、變成查無資料
foreach ([null, 'paid'] as $status)
foreach ([null, ['2026-12-01', '2026-12-15']] as $range)
foreach ([null, '3'] as $store)
foreach ([null, '0912', "Ken's", '100%'] as $keyword) {
    $q = array_filter(['status' => $status, 'from' => $range[0] ?? null, 'to' => $range[1] ?? null,
                       'store' => $store, 'keyword' => $keyword, 'per_page' => '100'], fn($v) => $v !== null);
    $want = expected($all, $q);
    foreach (['old', 'new'] as $ver) {
        $got = $ver === 'old' ? listOrdersOld($pdo, $q) : listOrders($pdo, OrderSearch::fromRequest($q));
        $rowsOk = !array_diff(array_column($got['rows'], 'id'), array_column($want, 'id'));  // 本頁每筆都符合條件
        $kind = ($got['total'] === 0 && $want) ? 2 : (($got['total'] === count($want) && $rowsOk) ? 0 : 1);
        $count[$ver][$kind]++;
    }
}
foreach ($count as $ver => [$ok, $wrong, $empty])
    echo ($ver === 'old' ? '舊版' : '新版') . "：32 種組合，正確 {$ok}、筆數或內容錯 {$wrong}、出錯變成查無資料 {$empty}\n";
```

用 PHP 篩的版本很慢，但邏輯簡單到一眼就能確認是對的，適合拿來當標準答案。

```figure caption="實際執行結果：32 種條件組合，舊版只對 11 種，新版全對" width="720"
<div style="font-family:var(--sans);font-size:15px;color:#1B2B3A;background:#F7F5F0;border-radius:10px;padding:20px 22px">
<div style="font-family:var(--mono);font-size:13px;color:#5A6B73;margin-bottom:10px">$ php combo_test.php 2&gt;/dev/null</div>
<table style="width:100%;margin:0;border-collapse:collapse;font-family:var(--sans);line-height:1.4;font-variant-numeric:tabular-nums">
<thead><tr style="text-align:left;border-bottom:2px solid #1B2B3A">
<th style="padding:8px 6px">版本</th><th style="padding:8px 6px;text-align:right">正確</th><th style="padding:8px 6px;text-align:right">筆數或內容錯</th><th style="padding:8px 6px;text-align:right">變成查無資料</th></tr></thead>
<tbody>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(176,58,46,.10)"><td style="padding:8px 6px">舊版（字串串接）</td><td style="padding:8px 6px;text-align:right">11</td><td style="padding:8px 6px;text-align:right;color:#B03A2E;font-weight:700">15</td><td style="padding:8px 6px;text-align:right;color:#B03A2E;font-weight:700">6</td></tr>
<tr style="background:rgba(47,127,120,.14)"><td style="padding:8px 6px;font-weight:700">新版（條件物件＋參數）</td><td style="padding:8px 6px;text-align:right;color:#2F7F78;font-weight:700">32</td><td style="padding:8px 6px;text-align:right">0</td><td style="padding:8px 6px;text-align:right">0</td></tr>
</tbody></table>
<div style="margin-top:14px;font-size:13.5px;color:#5A6B73;line-height:1.7">舊版的 11 種正確：沒有關鍵字的 8 種、只有關鍵字 0912 的 1 種，以及「Ken's」加上日期和門市、剛好應該是 0 筆的 2 種（出錯也顯示 0 筆，看起來就像對的）。<br>錯的 15 種：0912 搭配其他條件 7 種、100% 全部 8 種。變成查無資料的 6 種：Ken's 應該有資料的組合。</div>
</div>
```

舊版「正確」的 11 種裡，有 2 種只是巧合：那兩種組合本來就該是 0 筆，舊版出錯也回 0 筆。只看筆數的測試，會把這種錯誤當成通過。

再看排序和每頁筆數。把同一組網址參數分別丟給新舊兩版：

```figure caption="實際執行結果：同樣的網址參數，新舊兩版的處理方式；新版記在 ignored 的參數，可以顯示在列表上方提示使用者" width="760"
<div style="font-family:var(--sans);font-size:14.5px;color:#1B2B3A;background:#F7F5F0;border-radius:10px;padding:20px 22px">
<table style="width:100%;margin:0;border-collapse:collapse;line-height:1.45;font-variant-numeric:tabular-nums">
<thead><tr style="text-align:left;border-bottom:2px solid #1B2B3A">
<th style="padding:8px 6px">網址參數</th><th style="padding:8px 6px">舊版</th><th style="padding:8px 6px">新版</th></tr></thead>
<tbody>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:8px 6px;font-family:var(--mono);font-size:13px">sort=customer_phone</td><td style="padding:8px 6px;color:#B03A2E">照做，依電話排序</td><td style="padding:8px 6px">忽略 sort，依建立時間</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:8px 6px;font-family:var(--mono);font-size:13px">sort=LENGTH(customer_name)</td><td style="padding:8px 6px;color:#B03A2E">運算式照樣執行</td><td style="padding:8px 6px">忽略 sort，依建立時間</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:8px 6px;font-family:var(--mono);font-size:13px">sort=totl</td><td style="padding:8px 6px;color:#B03A2E">SQL 錯誤，查無資料</td><td style="padding:8px 6px">忽略 sort，依建立時間</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:8px 6px;font-family:var(--mono);font-size:13px">dir=desc,id</td><td style="padding:8px 6px;color:#B03A2E">照做，拼進 ORDER BY</td><td style="padding:8px 6px">忽略 dir，遞減</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:8px 6px;font-family:var(--mono);font-size:13px">per_page=50000</td><td style="padding:8px 6px;color:#B03A2E">本頁 50,000 筆</td><td style="padding:8px 6px">忽略 per_page，每頁 20</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:8px 6px;font-family:var(--mono);font-size:13px">status=paid&amp;from=2026-02-30</td><td style="padding:8px 6px;color:#B03A2E">共 18,556 筆，沒有提示</td><td style="padding:8px 6px">忽略 from，共 22,378 筆</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:8px 6px;font-family:var(--mono);font-size:13px">status=paid&amp;store=3 OR 1=1</td><td style="padding:8px 6px;color:#B03A2E">篩選失效，共 50,000 筆</td><td style="padding:8px 6px">忽略 store，共 22,378 筆</td></tr>
<tr style="background:rgba(47,127,120,.14)"><td style="padding:8px 6px">已付款依金額排序，翻完 224 頁</td><td style="padding:8px 6px;color:#B03A2E">21,788 張不同的訂單</td><td style="padding:8px 6px;color:#2F7F78;font-weight:700">22,378 張，沒有重複</td></tr>
</tbody></table>
<div style="margin-top:12px;font-size:13px;color:#5A6B73">已付款訂單共 22,378 筆，已付款且 3 號店 4,381 筆。</div>
</div>
```

`store=3 OR 1=1` 在新版被整個忽略：`ctype_digit` 只接受純數字，連「3」都不會留下。這是刻意的：參數格式不對，代表網址不是從畫面上的選單產生的，猜它的意思不如直接告訴使用者「這個條件沒有套用」。

## 白名單也是效能的承諾

排序白名單還有另一個用途：開放哪些排序、哪些條件，就要確認它們在資料變多時還撐得住。用 `EXPLAIN` 看新版最常見的幾種查詢（「預估列數」是資料庫的估計值，不是實際筆數）：

```sql
EXPLAIN SELECT id, order_no, store_id, customer_name, customer_phone, status, total, created_at FROM orders
 WHERE status = 'paid' AND created_at >= '2026-12-01' AND created_at < '2026-12-15' + INTERVAL 1 DAY
 ORDER BY created_at DESC, id DESC LIMIT 20;
-- 其餘四句只換 WHERE 與 ORDER BY，見下表
```

```figure caption="實際執行結果：五種常見查詢的 EXPLAIN（存取方式、使用的索引、預估列數、Extra）" width="760"
<div style="font-family:var(--sans);font-size:14.5px;color:#1B2B3A;background:#F7F5F0;border-radius:10px;padding:20px 22px">
<table style="width:100%;margin:0;border-collapse:collapse;line-height:1.45;font-variant-numeric:tabular-nums">
<thead><tr style="text-align:left;border-bottom:2px solid #1B2B3A">
<th style="padding:8px 6px">條件／排序</th><th style="padding:8px 6px">方式</th><th style="padding:8px 6px">索引</th><th style="padding:8px 6px;text-align:right">預估列數</th><th style="padding:8px 6px">Extra</th></tr></thead>
<tbody>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(47,127,120,.10)"><td style="padding:8px 6px">已付款＋日期／建立時間</td><td style="padding:8px 6px">range</td><td style="padding:8px 6px;font-family:var(--mono);font-size:12.5px">ix_status_created</td><td style="padding:8px 6px;text-align:right">993</td><td style="padding:8px 6px;font-size:13px">Using where</td></tr>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(47,127,120,.10)"><td style="padding:8px 6px">門市＋日期／建立時間</td><td style="padding:8px 6px">range</td><td style="padding:8px 6px;font-family:var(--mono);font-size:12.5px">ix_store_created</td><td style="padding:8px 6px;text-align:right">419</td><td style="padding:8px 6px;font-size:13px">Using where</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:8px 6px">已付款＋關鍵字／建立時間</td><td style="padding:8px 6px">range</td><td style="padding:8px 6px;font-family:var(--mono);font-size:12.5px">ix_status_created</td><td style="padding:8px 6px;text-align:right">25,022</td><td style="padding:8px 6px;font-size:13px">Using where</td></tr>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(217,164,65,.16)"><td style="padding:8px 6px">已付款／金額</td><td style="padding:8px 6px">range</td><td style="padding:8px 6px;font-family:var(--mono);font-size:12.5px">ix_status_created</td><td style="padding:8px 6px;text-align:right">25,022</td><td style="padding:8px 6px;font-size:13px">Using index condition; <b>Using filesort</b></td></tr>
<tr style="background:rgba(176,58,46,.10)"><td style="padding:8px 6px">只有關鍵字／建立時間</td><td style="padding:8px 6px;color:#B03A2E;font-weight:700">ALL</td><td style="padding:8px 6px">（無）</td><td style="padding:8px 6px;text-align:right">50,045</td><td style="padding:8px 6px;font-size:13px">Using where; <b>Using filesort</b></td></tr>
</tbody></table>
</div>
```

從這張表可以讀出三件事：

- **有建索引的組合（狀態或門市＋日期）只需要看幾百列。** 這是列表最常用的篩法，索引要對著它建。
- **`LIKE '%0912%'` 前面有 `%`，一般的索引用不上，只能整張表掃過一遍。** 資料越多越慢。如果電話搜尋很常用，可以考慮改成「電話完全符合」或「末幾碼符合」再建索引（本文沒有實作這個部分）。
- **依金額排序要額外排序（filesort）。** 每多開放一個排序欄位，就多一種查詢要顧。白名單不只是擋掉不合法的值，也是「這幾種排序我們確認過效能」的清單。

## 用 Laravel 的寫法

如果系統是 Laravel，查詢產生器（Query Builder）本身就會用參數綁定，條件可以用 `when()` 串起來，OR 要用 closure 包成一組。下面這段是示意，本文環境沒有 Laravel，**未實際執行**：

```php
$s = OrderSearch::fromRequest($request->query());   // 條件物件一樣要先做

$orders = DB::table('orders')
    ->when($s->status, fn ($q, $v) => $q->where('status', $v))
    ->when($s->from, fn ($q, $v) => $q->where('created_at', '>=', $v))
    ->when($s->to, fn ($q, $v) => $q->where('created_at', '<', Carbon::parse($v)->addDay()))
    ->when($s->store, fn ($q, $v) => $q->where('store_id', $v))
    ->when($s->keyword !== null, function ($q) use ($s) {
        $like = '%' . addcslashes($s->keyword, '%_\\') . '%';
        $q->where(fn ($w) => $w->where('customer_name', 'like', $like)
                               ->orWhere('customer_phone', 'like', $like));   // 包成一組括號
    })
    ->orderBy(OrderSearch::SORTS[$s->sort], $s->dir)   // 欄位名稱一樣只能來自白名單
    ->orderBy('id', $s->dir)
    ->paginate($s->perPage);
```

兩個要注意的地方：

- `orderBy()` 的欄位名稱不會被綁定，換成 Laravel 也一樣不能直接放使用者的輸入。
- `when()` 是用真假值判斷要不要套用，關鍵字是字串 `"0"` 時會被當成沒給，所以關鍵字那一行改用 `!== null` 判斷。

## 之後要加條件，只改三個地方

這個列表之後一定還會再加條件，例如「付款方式」。改成條件物件之後，新增一個條件只要：

1. 在 `OrderSearch` 加一個屬性，並在 `fromRequest` 寫它的檢查規則（付款方式也用一份允許的清單）。
2. 在 `buildWhere` 加一段 `if`，產生一段 SQL 和參數。
3. 在條件組合測試加一層 `foreach`，32 種變成 64 種，重新跑一次。

每一步都有固定的位置，不需要去讀整段字串串接、猜新的條件會不會和前面的 `OR` 撞在一起。

## 學到什麼

- **篩選結果「多了不該有的資料」，先把實際組出來的 SQL 印出來看。** 這次的 538 筆，看到 SQL 就知道是 OR 沒有括號。
- **畫面顯示「查無資料」，不代表真的沒資料。** 例外被接住、只寫進 log 時，要讓使用者看得出「查詢出錯」和「沒有符合的資料」是兩回事。
- **使用者輸入的值一律走參數。** 撇號、`%`、`OR 1=1` 都是同一個問題：輸入被當成 SQL 的一部分。
- **欄位名稱不能用參數，就用白名單。** 排序欄位、排序方向、每頁筆數，都只接受事先列出來的值。
- **排序一定要加上唯一的欄位收尾。** 金額、日期這種會重複的欄位，加上 `id` 之後，翻頁才不會重複或漏掉。
- **條件之間的組合要一起測。** 單一條件各自測過，不代表組合起來也對；用最直白的寫法當標準答案，把組合全部跑過。

如果你的後台列表也是一路加條件加上來的，出現「篩了還是看到不該有的資料」「某些名字一搜就查無資料」，問達工作室可以先把每種條件組合實際跑過一遍、找出哪些組合是錯的，再把查詢改成參數化與白名單的寫法，並留下一支之後加條件時能重複執行的組合測試。

> 本文的示範資料、舊版與新版程式、重現程式、條件組合測試、參數對照與 EXPLAIN，都在 Ubuntu 24.04 沙盒（PHP 8.3.6、MariaDB 10.11.14）實際執行過，文中的輸出與實際輸出相同；條件組合、參數對照與 EXPLAIN 三張圖，是把實際輸出重排成表格，數字未更動。EXPLAIN 的預估列數在執行 `ANALYZE TABLE` 之後取得，資料庫每次估計可能略有不同。記憶體與耗時是同一台沙盒新開程式各跑一次的結果，會依機器而不同。Laravel 的寫法沒有在本文環境執行；「PDO 不支援綁定欄位名稱」的說明取自 Laravel 官方文件。電話完全符合或末碼搜尋的做法沒有實作。
