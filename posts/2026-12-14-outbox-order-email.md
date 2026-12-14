---
title: 收到確認信卻查不到訂單，把寄信搬出交易後又變成有訂單沒信：用 outbox 表讓訂單和通知信對得上
date: 2026-12-14
category: 開發實作
summary: 寄確認信寫在下單的交易裡，後面的步驟失敗、交易 rollback，信卻已經寄出；寄信服務逾時，訂單還會跟著不成立。把寄信搬到 commit 之後，又變成訂單成立但信沒寄出、也沒人補寄。這篇用一個示範情境說明兩種寫法各會錯在哪裡，改用 outbox 表在同一個交易裡記下「要寄的信」、由背景程式寄出與重試，以及兩個背景程式同時跑、寄到一半當掉時怎麼避免重複寄送。文中 PHP 與 SQL 都在 MariaDB 實際執行過。
---

網店的客服在同一週接到兩種完全相反的抱怨。

第一種：「我收到『訂單已成立』的信，登入會員卻查不到這張訂單。」第二種：「我付款成功了，一直沒收到確認信，以為沒成功，又下了一次。」

工程師先查第一種，發現下單程式把寄確認信寫在資料庫交易裡：信寄出去之後，後面寫入付款紀錄的步驟失敗，整個交易 rollback，訂單不見了，信卻收不回來。於是把寄信搬到 commit 之後。第一種抱怨確實沒了，但寄信服務有一段時間連線逾時，那段期間成立的訂單全都沒有信，也沒有任何地方記著要補寄。

這兩種錯是同一個原因：**訂單寫在資料庫，信是另一個系統寄的，沒有一個交易能同時包住兩邊。** 這篇示範怎麼用對帳把兩種錯找出來，再改成 outbox 表，讓「訂單成立」和「要寄一封信」在同一個交易裡一起成立或一起取消。

以下的商店、訂單編號、信箱與時間都是虛構的示範情境。文中的 PHP 與 SQL 都在 Ubuntu 24.04、PHP 8.3.6、MariaDB 10.11.14 實際執行過，輸出與文中相同。寄信服務是示範用的假服務：「寄出」的信會用另一條連線寫進一張 `mailbox` 表，代表寄信服務那邊的寄送紀錄，不受下單交易影響，就像真的寄出去就收不回來。

## 先對帳：訂單表和寄送紀錄，用訂單編號對

客服的抱怨只能說明「有問題」，不知道有幾筆、是哪幾筆。第一步是把寄信服務的寄送紀錄匯出來，和訂單表用同一個鍵對。示範裡每封確認信都帶一個 `message_key`，格式是 `order-訂單編號-confirm`：

```sql
-- 訂單表 vs 寄信服務的寄送紀錄
SELECT
  (SELECT COUNT(*) FROM orders) AS 訂單,
  (SELECT COUNT(DISTINCT message_key) FROM mailbox) AS 寄出,
  (SELECT COUNT(*) FROM orders o
     WHERE NOT EXISTS (SELECT 1 FROM mailbox m WHERE m.message_key = CONCAT('order-', o.id, '-confirm'))) AS 有訂單沒信,
  (SELECT COUNT(DISTINCT m.message_key) FROM mailbox m
     WHERE NOT EXISTS (SELECT 1 FROM orders o WHERE m.message_key = CONCAT('order-', o.id, '-confirm'))) AS 有信沒訂單,
  (SELECT COUNT(*) - COUNT(DISTINCT message_key) FROM mailbox) AS 重複寄送
```

五個數字各代表一種狀況：「有信沒訂單」是第一種抱怨，「有訂單沒信」是第二種，「重複寄送」等一下改寫法時會用到。如果你的寄信紀錄裡沒有訂單編號，至少要有收件人和寄出時間，才能和訂單的信箱、成立時間對；兩邊完全對不起來的話，要先在信件裡加上可以追溯的編號，之後才查得了。

示範程式用同一組條件跑每一種寫法：下 100 張訂單（1001～1100），其中 4 張（1012、1037、1063、1088）在寫入付款紀錄時失敗；下 1041～1055 這 15 張訂單的期間，寄信服務連線逾時。

## 原本的寫法：在交易裡寄信

```php
// 寫法 1：在交易裡寄信
function place_v1(PDO $pdo, FakeMailer $mailer, array $o): string {
    $pdo->beginTransaction();
    try {
        insert_order($pdo, $o);
        $mailer->send("order-{$o['id']}-confirm", $o['email'], "訂單 {$o['id']} 已成立");
        insert_payment($pdo, $o);                       // 寄完信之後的步驟失敗 → rollback，但信已經寄出
        $pdo->commit();
        return '成立';
    } catch (Throwable $e) {
        $pdo->rollBack();                               // 寄信失敗也會走到這裡 → 訂單跟著不成立
        return '失敗：' . $e->getMessage();
    }
}
```

跑出來的結果：

```text
$ php demo.php v1
寫法 1｜100 張訂單：失敗：SMTP 連線逾時 × 15　失敗：寫入付款紀錄失敗 × 4　成立 × 81　
對帳｜訂單 81｜寄出 85｜有訂單沒信 0｜有信沒訂單 4｜重複寄送 0
```

這個寫法一次出兩種錯：

- **有信沒訂單 4 筆。** 付款紀錄寫入失敗的 4 張訂單被 rollback，但信在那之前就寄出了。
- **寄信服務一逾時，訂單就成立不了。** 1041～1055 這 15 位客人明明可以下單，只因為確認信寄不出去，整張訂單被取消。確認信只是通知，卻讓下單功能跟著寄信服務一起停擺。

還有一個示範沒量到、但正式環境會遇到的代價：真實的 SMTP 逾時常常要等好幾秒以上，這段時間交易一直開著，鎖住的資料列（例如[扣庫存那一列](https://hn83320589.github.io/wenda-studio/blog/prevent-overselling/)）其他人都在排隊。

```mermaid caption="寫法 1 的兩種失敗：信寄出後交易 rollback，信收不回來；寄信逾時則讓整張訂單被取消"
sequenceDiagram
    participant App as 下單程式
    participant DB as 資料庫（交易中）
    participant Mail as 寄信服務
    App->>DB: 新增訂單
    App->>Mail: 寄確認信
    Mail-->>App: 已寄出
    App->>DB: 寫入付款紀錄
    DB-->>App: 失敗
    App->>DB: ROLLBACK
    Note over DB,Mail: 訂單不見了，信已寄出
    App->>DB: （另一張訂單）新增訂單
    App->>Mail: 寄確認信
    Mail-->>App: 連線逾時
    App->>DB: ROLLBACK
    Note over App,DB: 只是信寄不出去，訂單也跟著取消
```

## 搬到 commit 之後：換成另一種錯

直覺的修法是先 commit，成功了再寄信，寄信失敗就記一行 log：

```php
// 寫法 2：commit 之後才寄信（節錄）
    try {
        $mailer->send("order-{$o['id']}-confirm", $o['email'], "訂單 {$o['id']} 已成立");
        return '成立';
    } catch (Throwable $e) {
        error_log("訂單 {$o['id']} 通知信寄送失敗：" . $e->getMessage(), 3, '/dev/null');
        return '成立，信沒寄出';                        // 只留一行 log，之後沒有人會補寄
    }
```

```text
$ php demo.php v2
寫法 2｜100 張訂單：失敗：寫入付款紀錄失敗 × 4　成立 × 81　成立，信沒寄出 × 15　
對帳｜訂單 96｜寄出 81｜有訂單沒信 15｜有信沒訂單 0｜重複寄送 0
```

有信沒訂單變成 0，寄信逾時也不再影響下單，96 張該成立的訂單都成立了。但逾時那段期間的 15 張訂單沒有信，而且除了一行 log，沒有任何地方記著「這 15 封還沒寄」。示範裡寄信失敗有被 `catch` 住；如果沒有，客人會在訂單已經成立的情況下看到錯誤頁，這正是第二種抱怨「以為沒成功又下了一次」的來源（這個情況示範程式沒有另外跑）。

另一個寫法 2 擋不住的情況：commit 完、寄信之前，程式剛好被重啟或當掉，信一樣不會寄，連 log 都沒有。

## outbox：同一個交易裡只「記下要寄的信」

問題的核心是寄信沒辦法 rollback。那就不要在下單時寄，改成在同一個交易裡寫一列「待寄的信」到 outbox 表，由另一支背景程式負責真的寄出去。訂單和這一列在同一個資料庫、同一個交易裡，要嘛一起成立，要嘛一起取消。

```sql
CREATE TABLE outbox (
    id              BIGINT AUTO_INCREMENT PRIMARY KEY,
    message_key     VARCHAR(100) NOT NULL UNIQUE,          -- 例如 order-1001-confirm
    kind            VARCHAR(30)  NOT NULL,                  -- 訊息種類：order_confirm……
    payload         JSON         NOT NULL,                  -- 寄信需要的資料
    status          ENUM('pending','sending','sent','failed') NOT NULL DEFAULT 'pending',
    attempts        INT          NOT NULL DEFAULT 0,
    next_attempt_at DATETIME(3)  NOT NULL DEFAULT NOW(3),
    locked_until    DATETIME(3)  NULL,
    last_error      VARCHAR(255) NULL,
    created_at      DATETIME(3)  NOT NULL DEFAULT NOW(3),
    sent_at         DATETIME(3)  NULL,
    KEY ix_due (status, next_attempt_at)
);
```

幾個欄位的用意：`message_key` 加唯一鍵，同一張訂單的確認信只會有一列；`attempts`、`next_attempt_at`、`last_error` 給重試用；`locked_until` 是背景程式認領時用的，下面會說明。

下單程式只多了一個 `INSERT`：

```php
// 寫法 3：outbox——同一個交易裡只「記下要寄的信」，由背景程式去寄
function place_v3(PDO $pdo, FakeMailer $mailer, array $o): string {
    $pdo->beginTransaction();
    try {
        insert_order($pdo, $o);
        $pdo->prepare("INSERT INTO outbox (message_key, kind, payload) VALUES (?, 'order_confirm', ?)")
            ->execute([
                "order-{$o['id']}-confirm",
                json_encode(['email' => $o['email'], 'subject' => "訂單 {$o['id']} 已成立"], JSON_UNESCAPED_UNICODE),
            ]);
        insert_payment($pdo, $o);                       // 失敗 → 訂單與 outbox 那一列一起 rollback
        $pdo->commit();
        return '成立';
    } catch (Throwable $e) {
        $pdo->rollBack();
        return '失敗：' . $e->getMessage();
    }
}
```

## 背景程式：認領、寄出、標記，失敗就延後重試

背景程式每隔一段時間做一輪：找出到期的訊息、先認領、寄出、標記為已寄；寄失敗就把 `attempts` 加 1，延後再試。

```php
// 認領：鎖住到期的列並改成 sending，SKIP LOCKED 讓另一個背景程式直接跳過已被鎖住的列
function claim(PDO $pdo, int $limit, int $lockSeconds): array {
    $pdo->beginTransaction();
    $rows = $pdo->query(
        "SELECT id, message_key, payload, attempts FROM outbox
          WHERE (status = 'pending' AND next_attempt_at <= NOW(3))
             OR (status = 'sending' AND locked_until < NOW(3))     -- 寄到一半當掉、鎖已過期的
          ORDER BY id LIMIT $limit
          FOR UPDATE SKIP LOCKED")->fetchAll();
    if ($rows) {
        $ids = implode(',', array_map('intval', array_column($rows, 'id')));
        $pdo->exec("UPDATE outbox SET status = 'sending', locked_until = NOW(3) + INTERVAL $lockSeconds SECOND
                     WHERE id IN ($ids)");
    }
    $pdo->commit();                                     // 認領完就 commit，寄信時不握著鎖
    return $rows;
}
```

寄送失敗時的處理（節錄自 `work_once`）：

```php
            $attempts = $r['attempts'] + 1;
            $status   = $attempts >= MAX_ATTEMPTS ? 'failed' : 'pending';   // failed 要有人收到警示
            $delay    = min(2 ** $attempts, 300);                           // 2、4、8……秒，最多 5 分鐘
            $pdo->prepare("UPDATE outbox SET status = ?, attempts = ?, last_error = ?, locked_until = NULL,
                                  next_attempt_at = NOW(3) + INTERVAL ? SECOND WHERE id = ?")
                ->execute([$status, $attempts, mb_substr($e->getMessage(), 0, 255), $delay, $r['id']]);
```

`MAX_ATTEMPTS` 在示範裡是 8。延後的秒數一次比一次長，寄信服務短暫故障時很快就會補上，長時間故障也不會每秒一直打過去。

同樣的 100 張訂單、同樣的失敗條件，示範裡背景程式在每張訂單之後輪詢一次，下單結束後每秒輪詢一次：

```text
$ php demo.php v3
寫法 3｜100 張訂單：失敗：寫入付款紀錄失敗 × 4　成立 × 96　
下單結束時 outbox 還有 15 封待重試
  第 2 秒輪詢：寄出 15、失敗 0
對帳｜訂單 96｜寄出 96｜有訂單沒信 0｜有信沒訂單 0｜重複寄送 0
```

付款失敗的 4 張，訂單和待寄的信一起 rollback，不會有信；逾時期間的 15 封留在 outbox，寄信服務恢復後的第一次重試就寄出了。客人那端的差別是：確認信晚一點到，但不會收到假的確認信，也不會因為寄信服務故障而下不了單。

```mermaid caption="outbox 的流程：下單交易只寫資料庫；背景程式認領、寄出、標記，失敗就延後重試，超過次數改成 failed 並發警示"
flowchart TD
    A[下單交易] --> B[新增訂單]
    B --> C[新增 outbox 一列<br/>status = pending]
    C --> D{COMMIT 成功？}
    D -->|否| E[訂單與待寄的信<br/>一起取消]
    D -->|是| F[背景程式輪詢]
    F --> G[認領到期的列<br/>FOR UPDATE SKIP LOCKED<br/>改成 sending]
    G --> H{寄出成功？}
    H -->|是| I[status = sent]
    H -->|否| J{attempts 達上限？}
    J -->|否| K[pending<br/>延後 2、4、8…秒]
    K --> F
    J -->|是| L[failed<br/>發警示給人處理]
```

## 兩個背景程式同時跑：不先認領，每封信都寄兩次

背景程式為了不中斷，常常會開兩個，或是部署新版時新舊版本重疊一段時間。如果背景程式只是「查出 pending 的列 → 寄 → 改成 sent」，兩個程式會查到同一批列。示範讓兩個背景程式同時處理 200 封待寄的信，每封寄送約 2 毫秒：

```text
$ php demo.php race naive
兩個背景程式、200 封、直接查 pending｜訂單 200｜寄出 200｜有訂單沒信 0｜有信沒訂單 0｜重複寄送 200
$ php demo.php race claim
兩個背景程式、200 封、先認領（SKIP LOCKED）｜訂單 200｜寄出 200｜有訂單沒信 0｜有信沒訂單 0｜重複寄送 0
```

直接查 pending 的版本，200 封幾乎每封都寄了兩次（同樣的測試跑了 5 次，重複 198～200 封）；先認領的版本跑了 6 次都是 0。

認領的關鍵是 `FOR UPDATE SKIP LOCKED`：第一個程式鎖住的列，第二個程式不等待、直接跳過去拿下一批，兩邊不會拿到同一列。認領完立刻改成 `sending` 並 commit，寄信時不握著資料庫的鎖。`SKIP LOCKED` 在 MariaDB 10.6、MySQL 8.0 之後才有；本文只在 MariaDB 10.11 實測。如果資料庫版本比較舊，可以改用[條件式 UPDATE](https://hn83320589.github.io/wenda-studio/blog/prevent-overselling/) 認領：`UPDATE ... SET status = 'sending' WHERE id = ? AND status = 'pending'`，受影響列數是 1 才算認領成功（這個替代寫法沒有在本文環境執行）。

## 寄完還沒標記就當掉：outbox 保證的是「至少一次」

剩下一個空檔：信寄出去了，背景程式在改成 `sent` 之前當掉。示範讓背景程式寄完第 3 封就結束，再啟動一個新的背景程式：

```text
$ php demo.php crash
背景程式當掉後：sending 8、sent 2
重新啟動的背景程式：寄出 8
對帳｜訂單 10｜寄出 10｜有訂單沒信 0｜有信沒訂單 0｜重複寄送 1
```

當掉時，前 2 封已標記；第 3 封寄出了但還是 `sending`；第 4～10 封認領了還沒寄。等 `locked_until` 過期，新的背景程式把這 8 封重新認領、寄出，10 封全部送達，但第 3 封寄了兩次。

這是 outbox 的本質：**它保證每封信至少寄一次，沒辦法保證剛好一次。** 寄信和改狀態是兩件事，中間的空檔不會消失，只能縮小和處理：

- **`locked_until` 要比最慢的一次寄送更長。** 示範用 2 秒是為了跑得快；鎖的時間太短，信還在寄，另一個背景程式就會把它當成「當掉了」重新認領。
- **把 `message_key` 帶給接收端。** 寄信服務如果支援用自訂編號去重，就把這個值傳過去；不支援的話，一封重複的確認信，代價遠比一封沒收到的小。
- **不能重複的動作，由接收端去重。** 如果 outbox 送出去的是「發點數」「通知倉庫出貨」這種做兩次會出事的事，接收端要用同一個鍵擋住第二次，做法和[冪等鍵防重複送出](https://hn83320589.github.io/wenda-studio/blog/idempotency-key-double-submit/)相同。

```figure caption="實際執行結果：寫法 1 有信沒訂單、寫法 2 有訂單沒信；outbox 兩者都是 0。兩個背景程式不先認領就重複寄送 200 封，寄完當掉則重複 1 封" width="760"
<div style="font-family:var(--mono);font-size:13px;line-height:1.85;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD">$ php demo.php v1</div>
<div>寫法 1｜100 張訂單：失敗：SMTP 連線逾時 × 15　失敗：寫入付款紀錄失敗 × 4　成立 × 81</div>
<div style="background:rgba(176,58,46,.28);border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;color:#fff">對帳｜訂單 81｜寄出 85｜有訂單沒信 0｜有信沒訂單 4｜重複寄送 0</div>
<div style="height:8px"></div>
<div style="color:#8FA3AD">$ php demo.php v2</div>
<div>寫法 2｜100 張訂單：失敗：寫入付款紀錄失敗 × 4　成立 × 81　成立，信沒寄出 × 15</div>
<div style="background:rgba(176,58,46,.28);border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;color:#fff">對帳｜訂單 96｜寄出 81｜有訂單沒信 15｜有信沒訂單 0｜重複寄送 0</div>
<div style="height:8px"></div>
<div style="color:#8FA3AD">$ php demo.php v3</div>
<div>寫法 3｜100 張訂單：失敗：寫入付款紀錄失敗 × 4　成立 × 96</div>
<div>下單結束時 outbox 還有 15 封待重試</div>
<div>&nbsp;&nbsp;第 2 秒輪詢：寄出 15、失敗 0</div>
<div style="background:rgba(47,127,120,.35);border-left:3px solid #2F7F78;margin:0 -12px;padding:0 9px;color:#fff">對帳｜訂單 96｜寄出 96｜有訂單沒信 0｜有信沒訂單 0｜重複寄送 0</div>
<div style="height:8px"></div>
<div style="color:#8FA3AD">$ php demo.php race naive</div>
<div style="background:rgba(176,58,46,.28);border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;color:#fff">兩個背景程式、200 封、直接查 pending｜訂單 200｜寄出 200｜有訂單沒信 0｜有信沒訂單 0｜重複寄送 200</div>
<div style="height:8px"></div>
<div style="color:#8FA3AD">$ php demo.php race claim</div>
<div style="background:rgba(47,127,120,.35);border-left:3px solid #2F7F78;margin:0 -12px;padding:0 9px;color:#fff">兩個背景程式、200 封、先認領（SKIP LOCKED）｜訂單 200｜寄出 200｜有訂單沒信 0｜有信沒訂單 0｜重複寄送 0</div>
<div style="height:8px"></div>
<div style="color:#8FA3AD">$ php demo.php crash</div>
<div>背景程式當掉後：sending 8、sent 2</div>
<div>重新啟動的背景程式：寄出 8</div>
<div>對帳｜訂單 10｜寄出 10｜有訂單沒信 0｜有信沒訂單 0｜重複寄送 1</div>
</div>
```

## 上線前要一起補的事

outbox 表上線之後，「信有沒有寄」從看不見變成查得到，但還要有人看：

- **`failed` 要通知到人。** 重試到上限還寄不出去的信，通常是信箱錯誤或寄信服務的設定有問題，要有人處理，不能只留在表裡。
- **盯兩個數字：待寄的數量、最舊一封待寄的建立時間。** 背景程式停了，這兩個數字會一直往上長；比起等客人來抱怨，這是最早看得到的訊號。
- **已寄出的列定期清理或封存。** outbox 會一直長大，`sent` 的列保留一段時間供查詢後就可以移走。
- **舊的「有訂單沒信」要補嗎，先問客服。** 用上面的對帳查詢可以列出歷史上漏寄的訂單，但幾天前的訂單突然收到「訂單已成立」，客人可能會更困惑；補寄前先和客服確認信件內容。

## 學到什麼

- **寄信沒辦法 rollback。** 只要寄信和寫資料庫分屬兩個系統，任何一種先後順序都會留下一個空檔：先寄，可能有信沒訂單；後寄，可能有訂單沒信。
- **先用對帳把錯誤變成數字。** 訂單表和寄送紀錄用同一個鍵對，「有信沒訂單」「有訂單沒信」「重複寄送」各幾筆，改寫法前後都用同一組數字比。
- **outbox 把空檔搬到可以重試的地方。** 下單交易只寫資料庫，要寄的信和訂單一起成立或取消；寄信交給背景程式，失敗就延後重試。
- **背景程式要先認領再寄。** 不認領，兩個背景程式就會重複寄送；`FOR UPDATE SKIP LOCKED` 或條件式 UPDATE 都可以讓一列只被一個程式拿到。
- **接受「至少一次」，並替重複做好準備。** 確認信重複可以接受；不能重複的動作，由接收端用同一個鍵去重。

如果你的系統也有「成立之後寄通知、呼叫另一個系統」的功能，而且偶爾對不上，問達工作室可以先幫你把兩邊的紀錄對出來，看清楚是哪一種錯、有幾筆，再一起決定要不要改成 outbox、背景程式怎麼部署。

> 本文的三種下單寫法、outbox 背景程式、兩個背景程式同時寄送的測試、背景程式當掉的測試（PHP 8.3.6）與資料表、對帳查詢（MariaDB 10.11.14），都在 Ubuntu 24.04 沙盒上實際執行過，文中的輸出與實際輸出相同；結果圖是把終端機輸出重排成圖片，文字未更動（每行最後的全形空白省略）。寄信服務是示範用的假服務，以資料表模擬寄送紀錄與逾時；付款紀錄寫入失敗以丟出例外模擬；寫法 2 與 `work_once` 的程式碼是節錄。「直接查 pending」的重複數在 5 次執行中介於 198～200。MySQL 8.0 的 `SKIP LOCKED`、條件式 UPDATE 的認領寫法、沒有 `catch` 時的錯誤頁、正式環境 SMTP 逾時的等待時間，都沒有在本文環境實際執行。
