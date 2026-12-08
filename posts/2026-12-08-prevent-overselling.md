---
title: 最後一件商品被兩個人同時買走，後台庫存還顯示 0：先查再扣擋不住超賣，包了交易也一樣
date: 2026-12-08
category: 開發實作
summary: 兩位客人幾乎同時結帳最後一件商品，兩張訂單都成立，後台庫存卻顯示 0，看不出任何異狀。這篇用一個示範情境，說明「先查庫存再扣」為什麼會超賣、為什麼只包交易沒有用，改成條件式 UPDATE 或 SELECT ... FOR UPDATE 的寫法與取捨，以及怎麼寫並行測試確認真的擋住了。文中 PHP 與 SQL 都在 MariaDB 實際執行過。
---

晚上 9 點，網店的限量手工鑰匙圈剩最後一件。兩位客人幾乎同一秒按下結帳，兩張訂單都成立、都付款成功。

後台的庫存欄位顯示 0，看起來一切正常。直到隔天出貨，倉庫才發現架上只有一件，只好打電話跟其中一位客人道歉退款。

回頭看程式，扣庫存的邏輯很直覺：先查還有沒有貨，有就扣、成立訂單，沒有就顯示「已售完」。單獨一個人買的時候，這段程式從來沒錯過。問題只在「同時」。

這篇示範怎麼在測試環境把這個狀況重現出來，再比較幾種寫法，最後用同一支並行測試確認修好了。

以下的商店、商品、買家與時間都是虛構的示範情境。文中的 PHP 與 SQL 都在 Ubuntu 24.04、PHP 8.3.6、MariaDB 10.11.14 實際執行過，輸出與文中相同。

## 問題出在「查」和「扣」中間的空檔

原本的寫法大概是這樣（節錄自示範程式，`$work` 是用來模擬查完庫存之後的處理時間，例如算價格、檢查折價券，下面的測試都設成 0）：

```php
// 寫法 1：先查庫存，程式算好新數字再寫回去（舊程式常見）
function buy_v1(PDO $pdo, int $productId, string $buyer, int $qty, int $work): string {
    $stock = $pdo->query("SELECT stock FROM products WHERE id = $productId")->fetchColumn();
    if ($stock < $qty) return '已售完';
    usleep($work);                                   // 算價格、檢查折價券……
    $pdo->prepare('UPDATE products SET stock = ? WHERE id = ?')
        ->execute([$stock - $qty, $productId]);
    $pdo->prepare('INSERT INTO orders (product_id, buyer, qty) VALUES (?, ?, ?)')
        ->execute([$productId, $buyer, $qty]);
    return '成立';
}
```

一個人買的時候沒問題。兩個人同時買，就會變成下面這樣：

```mermaid caption="先查再扣：兩個請求都在對方扣庫存之前查到「還有 1 件」，各自寫回 0"
sequenceDiagram
    participant A as 買家 A
    participant DB as 資料庫
    participant B as 買家 B
    A->>DB: SELECT stock
    B->>DB: SELECT stock
    DB-->>A: 1
    DB-->>B: 1
    Note over A,B: 兩邊都判斷「1 >= 1，可以買」
    A->>DB: UPDATE stock = 0，新增訂單
    B->>DB: UPDATE stock = 0，新增訂單
    Note over DB: 庫存 0，訂單 2 張
```

兩邊都把「自己算出來的 0」寫回去，第二次寫入蓋掉了第一次，庫存看起來完全正常。這也是這類問題難查的原因：**庫存欄位不會變成負數，只有拿訂單數去對才看得出來。** 所以就算在資料表加上 `CHECK (stock >= 0)`，也擋不住這種寫法。

## 先在測試環境重現

要確認修好了，得先能穩定重現。手動開兩個瀏覽器分頁按結帳，時間很難剛好對上；比較可靠的是寫一支小程式，讓多個程序約好同一個時間點一起下單，跑很多輪，統計有幾輪超賣。

```php
// 並行測試的核心（節錄）：N 個程序各開自己的連線，約好同一時間呼叫下單函式
$startAt = microtime(true) + 0.3;               // 所有程序約好同一時間出手
$pids = [];
for ($i = 1; $i <= $buyers; $i++) {
    $pid = pcntl_fork();
    if ($pid === 0) {
        $conn = db();                            // 每個買家自己的連線
        time_sleep_until($startAt);
        $fn($conn, 1, "buyer$i", 1, $work);
        exit(0);
    }
    $pids[] = $pid;
}
foreach ($pids as $pid) pcntl_waitpid($pid, $status);
// 接著查訂單數與剩餘庫存，訂單數大於開賣前的庫存就算這輪超賣
```

每一輪開始前把訂單清空、庫存設回去，結束後查兩個數字：成立了幾張訂單、庫存剩多少。重點是比對「訂單數」和「開賣前的庫存」，只看庫存會被騙。

先跑題目的情境：2 個人搶最後 1 件，跑 50 輪。

```text
$ php race.php 1 2 1 50 0
第 1 輪：成立訂單 2 張，剩餘庫存 0
寫法 1｜2 人搶 1 件、50 輪、處理時間 0 ms｜超賣的輪數 50／50｜單輪最多 2 張訂單｜庫存最低 0
```

50 輪全部超賣，而且每一輪的庫存都是 0。要提醒的是，這支測試刻意讓所有程序在同一個時間點出手，所以重現率很高；平常的流量下，兩個人要在幾毫秒內同時結帳的機會小得多。但限量、搶購、整點開賣這類情境，就是在製造這種「同時」。

## 包進交易，為什麼還是超賣

很多人的第一個反應是「加交易」。寫法 2 把同一段程式包進 `beginTransaction()` 和 `commit()`，其他不變。實際跑 20 個人搶 5 件，結果還是一樣超賣（數字在下面的結果圖）。

原因是交易保證的是「扣庫存和新增訂單一起成功或一起失敗」，並沒有保證「查到的數字到寫入時還成立」。MariaDB／MySQL 的 InnoDB 預設隔離等級是 REPEATABLE READ，交易裡一般的 `SELECT` 讀的是快照，不會鎖住那一列。兩個交易都讀到同一個數字，後到的 `UPDATE` 會等前一個 commit，然後照樣把自己算好的值寫上去。

補充一個版本差異：MariaDB 有一個設定 `innodb_snapshot_isolation`，開啟後，寫入「交易開始後已被別人改過」的資料列會直接報錯。本文環境（10.11）預設是關閉的；我在同一個環境把它開啟，再用寫法 2 跑 10 輪（20 人搶 5 件），10 輪都沒有超賣，但大部分買家拿到 `1020 Record has changed since last read` 錯誤，5 件每輪最多只賣出 3 件。依 MariaDB 的問題單（MDEV-35124、MDEV-35488），11.6 之後預設改為開啟，本文沒有在新版實測。不管哪一種，都不是我們要的結果：要嘛超賣，要嘛明明有貨卻買不到。

## 解法一：條件式 UPDATE，讓資料庫判斷夠不夠

把「判斷」搬進 `UPDATE` 的 `WHERE` 裡，扣得到才成立訂單：

```php
// 寫法 3：條件式 UPDATE，扣得到才成立訂單
function buy_v3(PDO $pdo, int $productId, string $buyer, int $qty, int $work): string {
    usleep($work);
    $pdo->beginTransaction();
    $upd = $pdo->prepare('UPDATE products SET stock = stock - ? WHERE id = ? AND stock >= ?');
    $upd->execute([$qty, $productId, $qty]);
    if ($upd->rowCount() !== 1) {                    // 0 列 = 庫存不夠，什麼都沒改
        $pdo->rollBack();
        return '已售完';
    }
    $pdo->prepare('INSERT INTO orders (product_id, buyer, qty) VALUES (?, ?, ?)')
        ->execute([$productId, $buyer, $qty]);
    $pdo->commit();
    return '成立';
}
```

這段的關鍵有三個：

- **`UPDATE` 會鎖住那一列，並且用最新的值判斷條件。** 後到的請求會等前一個 commit，再用扣完的庫存重新判斷 `stock >= ?`，不夠就一列都不改。
- **用受影響的列數決定結果。** `rowCount()` 是 1 才算扣到；是 0 就是售完，不用再另外查一次庫存。
- **`stock = stock - ?` 讓資料庫做減法。** 不要在程式裡算好新數字再寫回去，那正是寫法 1 被覆蓋的原因。

扣庫存和新增訂單放在同一個交易裡，新增訂單失敗時庫存會一起還原。

## 解法二：SELECT ... FOR UPDATE，需要多步判斷時用

如果下單前要先讀出資料做比較複雜的判斷，例如每人限購、會員等級、組合商品，一個 `WHERE` 寫不完，可以在交易裡用 `SELECT ... FOR UPDATE` 先鎖住那一列：

```php
// 寫法 4：交易裡用 SELECT ... FOR UPDATE 鎖住這一列，再判斷、再扣
function buy_v4(PDO $pdo, int $productId, string $buyer, int $qty, int $work): string {
    $pdo->beginTransaction();
    $sel = $pdo->prepare('SELECT stock FROM products WHERE id = ? FOR UPDATE');
    $sel->execute([$productId]);
    $stock = (int)$sel->fetchColumn();
    if ($stock < $qty) { $pdo->rollBack(); return '已售完'; }
    usleep($work);                                   // 這段時間別人會在 FOR UPDATE 排隊
    $pdo->prepare('UPDATE products SET stock = stock - ? WHERE id = ?')
        ->execute([$qty, $productId]);
    $pdo->prepare('INSERT INTO orders (product_id, buyer, qty) VALUES (?, ?, ?)')
        ->execute([$productId, $buyer, $qty]);
    $pdo->commit();
    return '成立';
}
```

代價是：從 `FOR UPDATE` 到 `commit` 這段時間，其他要買同一件商品的人都在排隊。所以鎖住之後只做必要的判斷和寫入，**不要在交易裡呼叫金流或其他外部服務**。比較穩的流程是先扣庫存、建立「待付款」訂單並 commit，再去付款；付款失敗或逾時，再把庫存加回去。

四種寫法用同一支並行測試，各跑 50 輪、每輪 20 個人搶 5 件：

```figure caption="實際執行結果：先查再扣的兩種寫法 50 輪全部超賣，有一輪 20 張訂單、庫存還剩 4；條件式 UPDATE 與 FOR UPDATE 每輪都剛好 5 張" width="760"
<div style="font-family:var(--mono);font-size:13.5px;line-height:1.85;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD">$ for v in 1 2 3 4; do php race.php $v 20 5 50 0; done</div>
<div style="height:8px"></div>
<div>第 1 輪：成立訂單 20 張，剩餘庫存 4</div>
<div style="background:rgba(176,58,46,.28);border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;color:#fff">寫法 1｜20 人搶 5 件、50 輪、處理時間 0 ms｜超賣的輪數 50／50｜單輪最多 20 張訂單｜庫存最低 1</div>
<div style="height:8px"></div>
<div>第 1 輪：成立訂單 20 張，剩餘庫存 3</div>
<div style="background:rgba(176,58,46,.28);border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;color:#fff">寫法 2｜20 人搶 5 件、50 輪、處理時間 0 ms｜超賣的輪數 50／50｜單輪最多 20 張訂單｜庫存最低 1</div>
<div style="height:8px"></div>
<div>第 1 輪：成立訂單 5 張，剩餘庫存 0</div>
<div style="background:rgba(47,127,120,.35);border-left:3px solid #2F7F78;margin:0 -12px;padding:0 9px;color:#fff">寫法 3｜20 人搶 5 件、50 輪、處理時間 0 ms｜超賣的輪數 0／50｜單輪最多 5 張訂單｜庫存最低 0</div>
<div style="height:8px"></div>
<div>第 1 輪：成立訂單 5 張，剩餘庫存 0</div>
<div style="background:rgba(47,127,120,.35);border-left:3px solid #2F7F78;margin:0 -12px;padding:0 9px;color:#fff">寫法 4｜20 人搶 5 件、50 輪、處理時間 0 ms｜超賣的輪數 0／50｜單輪最多 5 張訂單｜庫存最低 0</div>
</div>
```

寫法 1 的第 1 輪最誇張：20 個人都買到了，庫存還顯示 4。每個人都讀到 5，各自寫回 4，最後一筆寫入蓋掉了前面所有人。

## 購物車一次扣多項：固定順序，避免死結

購物車一次結帳多項商品時，每一項都用條件式 UPDATE 扣，整張單放在同一個交易裡。這時候要注意順序：A 的購物車是「商品 1、商品 2」，B 的是「商品 2、商品 1」，兩人同時結帳，A 鎖住 1 在等 2，B 鎖住 2 在等 1，資料庫偵測到死結，會讓其中一個交易失敗（MariaDB／MySQL 的錯誤碼是 1213）。

示範程式讓這兩張購物車同時結帳 10 輪，再改成「扣之前先依商品編號排序」跑 10 輪：

```text
$ php cart.php 0 10
照購物車順序，10 輪、共 20 次結帳：成立 × 10　錯誤 1213 × 10　
$ php cart.php 1 10
依商品編號排序，10 輪、共 20 次結帳：成立 × 20　
```

照購物車順序扣，每一輪都有一個人結帳失敗；排序之後全部成立。改法只有一行 `ksort($items)`，讓所有交易用同樣的順序去鎖。死結還是可能因為其他原因發生，所以遇到 1213 時，整個交易重試一次也是常見的保險。

選哪一種寫法，可以這樣判斷：

```mermaid caption="扣庫存寫法的選擇：能用一個 WHERE 判斷就用條件式 UPDATE"
flowchart TD
    A[要扣庫存] --> B{判斷只需要<br/>「庫存夠不夠」？}
    B -->|是| C[條件式 UPDATE<br/>看受影響列數]
    B -->|否，要讀出來<br/>做多項判斷| D[交易裡 SELECT ... FOR UPDATE]
    C --> E{一次扣多項商品？}
    D --> E
    E -->|是| F[依商品編號排序再扣<br/>遇到 1213 重試整個交易]
    E -->|否| G[扣庫存與建立訂單<br/>同一個交易 commit]
    F --> G
    G --> H[commit 之後才呼叫金流]
```

## 其他框架與資料庫

用 Laravel 的話，查詢產生器的 `decrement()` 會回傳受影響的列數，可以照同樣的思路寫（本文環境沒有 Laravel，這段**未實際執行**）：

```php
// Laravel 查詢產生器（未實際執行）
DB::transaction(function () use ($productId, $buyer, $qty) {
    $affected = DB::table('products')
        ->where('id', $productId)
        ->where('stock', '>=', $qty)
        ->decrement('stock', $qty);
    if ($affected !== 1) {
        throw new RuntimeException('已售完');      // 丟出例外，交易自動 rollback
    }
    DB::table('orders')->insert(['product_id' => $productId, 'buyer' => $buyer, 'qty' => $qty]);
});
```

需要先鎖再判斷時，Laravel 對應的是 `lockForUpdate()`。SQL Server 的條件式 UPDATE 寫法相同，受影響列數用 `@@ROWCOUNT` 取得；先鎖再讀則常用 `WITH (UPDLOCK, ROWLOCK)`。這兩個也沒有在本文環境執行，使用前請在自己的測試環境用同樣的並行測試確認。

如果你的系統已經用了[庫存流水帳](https://hn83320589.github.io/wenda-studio/blog/inventory-ledger/)，扣庫存時一樣要先鎖住或條件式更新那個商品的餘額，再寫流水帳，道理相同。

## 學到什麼

- **超賣出在「查」和「扣」之間的空檔。** 程式裡先查再判斷，空檔就存在；同時下單的人越多，越容易踩到。
- **只看庫存會被騙。** 先查再扣的寫法，庫存常常不會變成負數，要拿訂單數和開賣前的庫存對。
- **交易不等於防超賣。** 一般的 `SELECT` 不會鎖，要嘛把判斷放進 `UPDATE` 的 `WHERE`，要嘛用 `FOR UPDATE` 先鎖住。
- **鎖越短越好，順序要固定。** 交易裡不呼叫外部服務，多項商品依同一個順序扣。
- **用並行測試驗收。** 單人手動測永遠是對的，要讓很多個連線同時出手、跑很多輪，才知道真的擋住了。

如果你的系統也出現過「訂單比貨多」或「庫存對不上」，問達工作室可以幫你找出所有扣庫存的地方、補上並行測試，再一起決定改成哪一種寫法。

> 本文的四種下單寫法、並行測試程式、購物車死結測試（PHP 8.3.6）與資料表（MariaDB 10.11.14），都在 Ubuntu 24.04 沙盒上實際執行過，文中的輸出與實際輸出相同；結果圖是把終端機輸出重排成圖片，文字未更動。並行測試的程式碼是節錄，不是完整檔案；死結測試只列出執行結果。`innodb_snapshot_isolation` 開啟後的行為在同一環境實測過；MariaDB 11.6 之後的預設值取自 MariaDB 的問題單，沒有實測。Laravel、SQL Server 與 MySQL 8 的部分沒有實際執行。
