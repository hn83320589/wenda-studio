---
title: 系統說還有 12 盒，倉庫只數到 7 盒：庫存別直接改數字，改成每次異動記一筆流水帳
date: 2026-12-04
category: 開發實作
summary: 庫存欄位只存結果，數字一旦對不上，就沒有任何線索能查是哪一步改錯。這篇用一個示範情境，說明庫存流水帳怎麼設計：每次異動記一筆原因、單號與經手人，所有入口走同一個程序，用唯一鍵擋重複，每晚對帳抓出繞過流水帳的舊程式。文中 SQL 都在 MariaDB 實際執行過。
---

12 月 3 日下班前盤點，倉管回報：「M8 不鏽鋼螺絲，系統寫 12 盒，架上只有 7 盒。」

第一個反應通常是「有人拿了沒登記」或「出貨點錯」。但翻了這幾天的出貨單，數量都對；問了倉庫，也沒人動過。最後只能在後台把 12 改成 7，然後祈禱下次不要再發生。

問題是：差的那 5 盒到底去哪了？系統答不出來。不是因為程式有多複雜，而是因為它從一開始就只記了「現在剩幾盒」，沒有記「為什麼變成這個數字」。

以下的商店、商品、單號、帳號與時間都是虛構的示範情境。文中的 SQL 都在 Ubuntu 24.04、MariaDB 10.11.14 用示範資料實際執行過，輸出與文中相同。

## 原本的設計：四個地方各自去改同一個數字

先看原本的資料表。庫存就是商品表上的一個欄位：

```sql
CREATE TABLE products (
  id INT PRIMARY KEY, sku VARCHAR(20), name VARCHAR(50),
  stock INT NOT NULL, updated_at DATETIME
);
```

系統裡會改這個欄位的地方有四個：結帳時扣、進貨時加、取消訂單時加回、後台商品編輯可以直接改數字。把這一週的異動照順序重演一次：

```sql
-- 11/28 後台商品編輯：盤點後直接把數字改成 10
UPDATE products SET stock = 10,          updated_at = '2026-11-28 17:40' WHERE id = 101;
-- 12/01 進貨入庫功能
UPDATE products SET stock = stock + 20,  updated_at = '2026-12-01 09:05' WHERE id = 101;
-- 12/01 結帳 API：SO-1041 買 8 盒
UPDATE products SET stock = stock - 8,   updated_at = '2026-12-01 11:32' WHERE id = 101;
-- 12/02 結帳 API：SO-1042 買 5 盒
UPDATE products SET stock = stock - 5,   updated_at = '2026-12-02 10:15' WHERE id = 101;
-- 12/02 客服在後台取消 SO-1042，加回 5 盒
UPDATE products SET stock = stock + 5,   updated_at = '2026-12-02 16:48' WHERE id = 101;
-- 12/03 凌晨「未付款逾時自動取消」批次，又把 SO-1042 取消一次
UPDATE products SET stock = stock + 5,   updated_at = '2026-12-03 02:00' WHERE id = 101;
-- 12/03 結帳 API：SO-1043 買 15 盒
UPDATE products SET stock = stock - 15,  updated_at = '2026-12-03 14:20' WHERE id = 101;
```

註解是為了讓你看懂才加的。真實情況是：這七句 SQL 分散在四支不同的程式裡，執行完什麼都沒留下。重演完，資料庫裡能查到的只有這一列：

```text
+-----+------------+-------+---------------------+
| id  | sku        | stock | updated_at          |
+-----+------------+-------+---------------------+
| 101 | BLT-M8-100 |    12 | 2026-12-03 14:20:00 |
+-----+------------+-------+---------------------+
```

真正的原因在倒數第二句：SO-1042 被客服取消了一次，凌晨的批次又取消了一次，5 盒被加回兩次。架上的實際數量是 10 + 20 − 8 − 15 = 7（SO-1042 取消了，貨沒有出去），系統卻是 12。

但只看這一列，你不會知道有 SO-1042 這張單，更不會知道它被加回兩次。`updated_at` 只告訴你最後一次是誰改的，前面六次全部被蓋掉了。要追，只能去翻每支程式的 log（如果有寫的話），再一筆一筆拼回去。

```mermaid caption="上方：每個入口直接改同一個數字，改完不留痕跡；下方：每個入口都記一筆異動，庫存是加總出來的"
flowchart TB
    subgraph OLD["只存結果"]
        direction TB
        a1["結帳 API"] --> S["products.stock<br/>只有一個數字"]
        a2["客服取消訂單"] --> S
        a3["逾時取消批次"] --> S
        a4["後台商品編輯"] --> S
    end
    subgraph NEW["流水帳"]
        direction TB
        b1["結帳 API"] --> P["move_stock<br/>同一個交易"]
        b2["客服取消訂單"] --> P
        b3["逾時取消批次"] --> P
        b4["進貨、盤點"] --> P
        P --> L["stock_movements<br/>每次異動一列"]
        P --> C["products.stock<br/>只是快取"]
    end
    OLD ~~~ NEW
    style S fill:#F6D5CF,stroke:#B03A2E
    style L fill:#DCEAE7,stroke:#2F7F78
```

## 改成流水帳：每次異動記一筆，庫存是加總出來的

做法跟記帳一樣：不直接改餘額，而是每一筆收支各記一行，餘額由全部加總得出。庫存的「收支」就是每一次進貨、出庫、退回、盤點差異。

```sql
CREATE TABLE products (
  id    INT PRIMARY KEY,
  sku   VARCHAR(20) NOT NULL,
  name  VARCHAR(50) NOT NULL,
  stock INT NOT NULL DEFAULT 0          -- 快取：只能由 move_stock 更新，永遠等於流水帳合計
);

CREATE TABLE stock_movements (
  id         BIGINT AUTO_INCREMENT PRIMARY KEY,
  product_id INT NOT NULL,
  qty        INT NOT NULL,              -- 正數入庫、負數出庫
  reason     VARCHAR(10) NOT NULL,      -- 為什麼動
  ref_no     VARCHAR(30) NOT NULL,      -- 哪一張單據造成的
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  created_by VARCHAR(30) NOT NULL,      -- 誰（或哪支程式）動的
  note       VARCHAR(200) NULL,
  CONSTRAINT fk_move_product FOREIGN KEY (product_id) REFERENCES products (id),
  CONSTRAINT ck_move_qty     CHECK (qty <> 0),
  CONSTRAINT ck_move_reason  CHECK (reason IN ('期初', '進貨', '訂單出庫', '取消退回', '盤點調整', '更正')),
  KEY ix_move_product (product_id, id)
);
```

欄位不多，重點在幾條規則：

1. **只新增，不修改、不刪除。** 記錯了不去改那一筆，而是再記一筆「更正」把它沖回來。這樣每一次錯誤和修正都看得到。
2. **數量帶正負號。** 入庫是正數、出庫是負數，目前庫存就是 `SUM(qty)`，不用依原因判斷要加還是減。
3. **每一筆都要回答四個問題：** 動了多少（`qty`）、為什麼（`reason`）、哪張單據（`ref_no`）、誰動的（`created_by`）。後面查問題全靠這四欄。
4. **盤點不直接改數字。** 實點 7、系統 12，就記一筆 −5 的「盤點調整」。差異本身就是要追的線索，覆蓋掉就沒了。
5. **`products.stock` 保留，但只當快取。** 商品列表、下單檢查要讀目前庫存，每次都加總整張流水帳不划算；所以保留這個欄位，但規定它只能和流水帳在同一個交易裡一起改。

`reason` 用 `CHECK` 限定成幾個固定值，避免同一件事被寫成「取消」、「退回」、「取消退貨」三種說法，之後統計時對不起來。

## 所有入口都走同一個程序

規則 5 要靠程式保證，最直接的做法是把「記一筆、改快取」包成一個預存程序，所有改庫存的地方都只能呼叫它：

```sql
DELIMITER //
CREATE PROCEDURE move_stock(
  IN p_product INT, IN p_qty INT, IN p_reason VARCHAR(10),
  IN p_ref VARCHAR(30), IN p_by VARCHAR(30), IN p_note VARCHAR(200))
BEGIN
  DECLARE EXIT HANDLER FOR SQLEXCEPTION
  BEGIN
    ROLLBACK;     -- 任何一步失敗，兩邊都不寫
    RESIGNAL;     -- 把原本的錯誤丟回給呼叫端
  END;

  START TRANSACTION;
  INSERT INTO stock_movements (product_id, qty, reason, ref_no, created_by, note)
  VALUES (p_product, p_qty, p_reason, p_ref, p_by, p_note);
  UPDATE products SET stock = stock + p_qty WHERE id = p_product;
  COMMIT;
END //
DELIMITER ;
```

不一定要用預存程序。如果團隊習慣把邏輯放在應用程式，就寫一個共用的 `MoveStock()` 函式，在同一個交易裡做這兩句，效果一樣；重點是「只有一個入口」，不是用哪種語言寫。

用預存程序時，有兩個行為要先知道，我都實際測過：

- **失敗時真的兩邊都不寫。** 我在測試庫的商品表加上 `CHECK (stock >= 0)`，讓扣庫存那一句失敗，結果流水帳那一筆也一起被退回，筆數和庫存都維持原狀。
- **它會提交外層的交易。** MariaDB 在交易進行中執行 `START TRANSACTION`，會先把前面的交易自動提交。我在外層先開交易、新增一筆資料、呼叫 `move_stock`、再 `ROLLBACK`，那筆資料還是留下來了。所以如果呼叫端本身已經在交易裡（例如「建立訂單＋扣庫存」要一起成功），就不要在程序裡開交易，改由呼叫端控制，或改用應用程式裡的共用函式。

## 同一週重演一次：庫存卡一眼看出問題

先假設流水帳已經上線，但還沒加任何防重複的限制。把同一週的異動改成呼叫 `move_stock` 重演（`SET TIMESTAMP` 只是為了讓示範資料的時間固定）：

```sql
INSERT INTO products (id, sku, name) VALUES (101, 'BLT-M8-100', '不鏽鋼六角螺絲 M8（100 入）');

SET TIMESTAMP = UNIX_TIMESTAMP('2026-11-28 17:40:00');
CALL move_stock(101,  10, '期初',     'INIT-1128',   'wh.chen',  '導入流水帳前盤點');
SET TIMESTAMP = UNIX_TIMESTAMP('2026-12-01 09:05:00');
CALL move_stock(101,  20, '進貨',     'PO-2026-118', 'wh.chen',  NULL);
SET TIMESTAMP = UNIX_TIMESTAMP('2026-12-01 11:32:00');
CALL move_stock(101,  -8, '訂單出庫', 'SO-1041',     'web',      NULL);
SET TIMESTAMP = UNIX_TIMESTAMP('2026-12-02 10:15:00');
CALL move_stock(101,  -5, '訂單出庫', 'SO-1042',     'web',      NULL);
SET TIMESTAMP = UNIX_TIMESTAMP('2026-12-02 16:48:00');
CALL move_stock(101,   5, '取消退回', 'SO-1042',     'cs.lin',   '客人來電取消');
SET TIMESTAMP = UNIX_TIMESTAMP('2026-12-03 02:00:00');
CALL move_stock(101,   5, '取消退回', 'SO-1042',     'batch.cancel_unpaid', '未付款逾時');
SET TIMESTAMP = UNIX_TIMESTAMP('2026-12-03 14:20:00');
CALL move_stock(101, -15, '訂單出庫', 'SO-1043',     'web',      NULL);
SET TIMESTAMP = DEFAULT;
```

庫存一樣是 12，錯誤本身沒有被擋下來。差別在於，現在可以把這個商品的每一筆異動列出來，用視窗函數算出每一步之後的結存，也就是倉管熟悉的「庫存卡」：

```sql
SELECT DATE_FORMAT(created_at, '%m/%d %H:%i') AS 時間,
       reason                                 AS 原因,
       ref_no                                 AS 單號,
       qty                                    AS 異動,
       SUM(qty) OVER (ORDER BY id)            AS 結存,
       created_by                             AS 操作者
  FROM stock_movements
 WHERE product_id = 101
 ORDER BY id;
```

```figure caption="實際執行結果：同樣是 12 盒，只存結果的表只留下最後一次修改；流水帳的庫存卡可以直接看到 SO-1042 被退回兩次" width="760"
<div style="font-family:var(--mono);font-size:14px;line-height:1.85;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD;font-family:var(--sans)">只存結果：products 表能查到的只有這一列</div>
<div style="height:6px"></div>
<div style="white-space:pre;color:#8FA3AD"><span style="display:inline-block;width:60px">id</span><span style="display:inline-block;width:130px">sku</span><span style="display:inline-block;width:70px;text-align:right">stock</span><span style="display:inline-block;width:220px;text-align:right">updated_at</span></div>
<div style="white-space:pre;color:#fff"><span style="display:inline-block;width:60px">101</span><span style="display:inline-block;width:130px">BLT-M8-100</span><span style="display:inline-block;width:70px;text-align:right">12</span><span style="display:inline-block;width:220px;text-align:right">2026-12-03 14:20:00</span></div>
<div style="height:20px;border-bottom:1px dashed #3C5163;margin-bottom:14px"></div>
<div style="color:#8FA3AD;font-family:var(--sans)">流水帳：同一個商品的庫存卡</div>
<div style="height:6px"></div>
<div style="white-space:pre;color:#8FA3AD"><span style="display:inline-block;width:118px">時間</span><span style="display:inline-block;width:92px">原因</span><span style="display:inline-block;width:118px">單號</span><span style="display:inline-block;width:52px;text-align:right">異動</span><span style="display:inline-block;width:62px;text-align:right">結存</span><span style="display:inline-block;width:24px"></span><span style="display:inline-block;width:190px">操作者</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:118px">11/28 17:40</span><span style="display:inline-block;width:92px">期初</span><span style="display:inline-block;width:118px">INIT-1128</span><span style="display:inline-block;width:52px;text-align:right">10</span><span style="display:inline-block;width:62px;text-align:right">10</span><span style="display:inline-block;width:24px"></span><span style="display:inline-block;width:190px">wh.chen</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:118px">12/01 09:05</span><span style="display:inline-block;width:92px">進貨</span><span style="display:inline-block;width:118px">PO-2026-118</span><span style="display:inline-block;width:52px;text-align:right">20</span><span style="display:inline-block;width:62px;text-align:right">30</span><span style="display:inline-block;width:24px"></span><span style="display:inline-block;width:190px">wh.chen</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:118px">12/01 11:32</span><span style="display:inline-block;width:92px">訂單出庫</span><span style="display:inline-block;width:118px">SO-1041</span><span style="display:inline-block;width:52px;text-align:right">-8</span><span style="display:inline-block;width:62px;text-align:right">22</span><span style="display:inline-block;width:24px"></span><span style="display:inline-block;width:190px">web</span></div>
<div style="white-space:pre;background:rgba(201,134,31,.22);border-left:3px solid #C9861F;margin:0 -12px;padding:0 9px;color:#fff"><span style="display:inline-block;width:118px">12/02 10:15</span><span style="display:inline-block;width:92px">訂單出庫</span><span style="display:inline-block;width:118px">SO-1042</span><span style="display:inline-block;width:52px;text-align:right">-5</span><span style="display:inline-block;width:62px;text-align:right">17</span><span style="display:inline-block;width:24px"></span><span style="display:inline-block;width:190px">web</span></div>
<div style="white-space:pre;background:rgba(201,134,31,.22);border-left:3px solid #C9861F;margin:0 -12px;padding:0 9px;color:#fff"><span style="display:inline-block;width:118px">12/02 16:48</span><span style="display:inline-block;width:92px">取消退回</span><span style="display:inline-block;width:118px">SO-1042</span><span style="display:inline-block;width:52px;text-align:right">5</span><span style="display:inline-block;width:62px;text-align:right">22</span><span style="display:inline-block;width:24px"></span><span style="display:inline-block;width:190px">cs.lin</span></div>
<div style="white-space:pre;background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff"><span style="display:inline-block;width:118px">12/03 02:00</span><span style="display:inline-block;width:92px">取消退回</span><span style="display:inline-block;width:118px">SO-1042</span><span style="display:inline-block;width:52px;text-align:right">5</span><span style="display:inline-block;width:62px;text-align:right">27</span><span style="display:inline-block;width:24px"></span><span style="display:inline-block;width:190px">batch.cancel_unpaid</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:118px">12/03 14:20</span><span style="display:inline-block;width:92px">訂單出庫</span><span style="display:inline-block;width:118px">SO-1043</span><span style="display:inline-block;width:52px;text-align:right">-15</span><span style="display:inline-block;width:62px;text-align:right">12</span><span style="display:inline-block;width:24px"></span><span style="display:inline-block;width:190px">web</span></div>
</div>
```

（上圖是把 `mariadb -t` 的表格輸出去掉框線後重排的，數字與實際輸出相同。）

SO-1042 出庫 5 盒，卻退回了兩次、一次是客服、一次是凌晨的批次。原因、時間、經手的程式全部都在，不用再去翻 log。

不想一個商品一個商品看，也可以直接找「同一張單、同一個原因出現兩次以上」的紀錄：

```sql
SELECT p.sku, m.ref_no AS 單號, m.reason AS 原因, COUNT(*) AS 次數, SUM(m.qty) AS 合計
  FROM stock_movements m JOIN products p ON p.id = m.product_id
 GROUP BY p.sku, m.ref_no, m.reason
HAVING COUNT(*) > 1;
```

```text
+------------+---------+--------------+--------+--------+
| sku        | 單號    | 原因         | 次數   | 合計   |
+------------+---------+--------------+--------+--------+
| BLT-M8-100 | SO-1042 | 取消退回     |      2 |     10 |
+------------+---------+--------------+--------+--------+
```

找到之後怎麼修？照規則 1，不刪那一筆，而是補一筆「更正」沖回去，備註寫清楚沖的是哪一筆：

```sql
CALL move_stock(101, -5, '更正', 'FIX-1204-01', 'wh.chen', '沖銷 SO-1042 重複的取消退回（12/03 02:00 那筆）');
SELECT id, sku, stock FROM products;
```

```text
+-----+------------+-------+
| id  | sku        | stock |
+-----+------------+-------+
| 101 | BLT-M8-100 |     7 |
+-----+------------+-------+
```

系統和架上都是 7 盒，而且半年後有人問「為什麼這裡有一筆 −5 的更正」，答案就寫在同一張表裡。

## 用唯一鍵擋住第二次退回

看得到之後，下一步是讓同樣的錯誤寫不進來。同一個商品、同一張單、同一個原因，正常情況只會出現一次，這正好可以交給資料庫的唯一鍵：

```sql
ALTER TABLE stock_movements
  ADD CONSTRAINT uk_move_ref UNIQUE (product_id, reason, ref_no);
```

在一個全新的資料庫建好表、加上這個唯一鍵，再把同一週重演一次。凌晨批次那一筆被資料庫拒絕：

```text
ERROR 1062 (23000) at line 14: Duplicate entry '101-取消退回-SO-1042' for key 'uk_move_ref'
```

因為 `move_stock` 失敗時會整個退回，商品表的快取也沒有被加 5。重演結束後庫存卡只有六筆，結存是 7，和架上一致。

這裡有兩件事要講清楚：

- **唯一鍵是最後一道防線，不是根本解法。** 真正的問題是兩個地方都能取消同一張訂單，而且取消前沒有確認訂單狀態。訂單那邊也要修：取消時用「只有狀態還是未付款才改成已取消」的條件更新，改到 0 列就代表別人已經取消過了，不要再退庫存。這是另一個主題，之後再寫。
- **`ref_no` 要放對層級。** 如果你的系統允許同一張訂單分好幾次部分取消，`ref_no` 就要用取消單號，而不是訂單編號，否則第二次合法的部分取消也會被擋下來。

## 每晚對帳：抓出繞過流水帳的舊程式

設計得再好，實際導入時一定會有漏網之魚：某個沒人記得的舊頁面、某支直接下 SQL 的匯入腳本，還是會跳過 `move_stock` 直接改 `products.stock`。示範資料裡，我另外加了兩個商品，然後模擬一個沒改到的舊「商品編輯」頁面：

```sql
-- 舊的「商品編輯」頁面還沒改，存檔時直接把表單上的庫存寫回去
UPDATE products SET stock = 50 WHERE id = 102;
```

這種事不會報錯，只能靠對帳抓。每晚排一支查詢，比對快取和流水帳合計，有差異就通知：

```sql
SELECT p.sku,
       p.stock                         AS 快取庫存,
       COALESCE(SUM(m.qty), 0)         AS 流水帳合計,
       p.stock - COALESCE(SUM(m.qty), 0) AS 差異
  FROM products p
  LEFT JOIN stock_movements m ON m.product_id = p.id
 GROUP BY p.id, p.sku, p.stock
HAVING 差異 <> 0;
```

```figure caption="實際執行結果：舊頁面繞過流水帳之前，對帳查詢沒有任何一列；之後馬上抓到平華司差了 18 盒" width="720"
<div style="font-family:var(--mono);font-size:14px;line-height:1.85;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD;font-family:var(--sans)">繞過之前執行對帳</div>
<div style="color:#7FC4A8;white-space:pre">（沒有任何一列：三個商品的快取都等於流水帳合計）</div>
<div style="height:14px;border-bottom:1px dashed #3C5163;margin-bottom:12px"></div>
<div style="color:#8FA3AD;font-family:var(--sans)">舊頁面執行 UPDATE products SET stock = 50 WHERE id = 102 之後</div>
<div style="height:6px"></div>
<div style="white-space:pre;color:#8FA3AD"><span style="display:inline-block;width:140px">sku</span><span style="display:inline-block;width:110px;text-align:right">快取庫存</span><span style="display:inline-block;width:130px;text-align:right">流水帳合計</span><span style="display:inline-block;width:90px;text-align:right">差異</span></div>
<div style="white-space:pre;background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff"><span style="display:inline-block;width:140px">WSH-M8-100</span><span style="display:inline-block;width:110px;text-align:right">50</span><span style="display:inline-block;width:130px;text-align:right">32</span><span style="display:inline-block;width:90px;text-align:right">18</span></div>
</div>
```

差異 18 只告訴你「有人繞過了」，不會告訴你是誰；但它會在當天晚上就出現，而不是等到下個月盤點。這時回頭查當天有誰用過商品編輯頁，範圍就小很多。

另一支值得每晚跑的，是業務規則的檢查，例如「同一張訂單退回的數量比出庫還多」：

```sql
SELECT p.sku, m.ref_no AS 訂單,
       SUM(CASE WHEN m.reason = '訂單出庫' THEN -m.qty ELSE 0 END) AS 出庫,
       SUM(CASE WHEN m.reason = '取消退回' THEN  m.qty ELSE 0 END) AS 退回
  FROM stock_movements m JOIN products p ON p.id = m.product_id
 WHERE m.reason IN ('訂單出庫', '取消退回')
 GROUP BY p.sku, m.ref_no
HAVING 退回 > 出庫;
```

拿前面還沒加唯一鍵、還沒更正的那份資料執行，它會抓到同一筆：

```text
+------------+---------+--------+--------+
| sku        | 訂單    | 出庫   | 退回   |
+------------+---------+--------+--------+
| BLT-M8-100 | SO-1042 |      5 |     10 |
+------------+---------+--------+--------+
```

唯一鍵擋得住「同一個單號寫兩次」，擋不住「用兩個不同的取消單號退了兩次」；這支查詢兩種都抓得到。

如果想從根本上讓繞過的程式寫不進去，可以用資料庫權限：應用程式的帳號不給 `stock` 欄位的更新權限，也不給流水帳的新增與刪除權限，只給執行 `move_stock` 的權限。

```sql
CREATE USER IF NOT EXISTS 'shop_app'@'localhost' IDENTIFIED BY 'demo';
GRANT SELECT ON shop.* TO 'shop_app'@'localhost';
GRANT INSERT (id, sku, name), UPDATE (sku, name) ON shop.products TO 'shop_app'@'localhost';
GRANT EXECUTE ON PROCEDURE shop.move_stock TO 'shop_app'@'localhost';
```

用這個帳號執行的結果：

```text
UPDATE products SET stock = 50 WHERE id = 103
ERROR 1143 (42000) at line 1: UPDATE command denied to user 'shop_app'@'localhost' for column 'stock' in table 'products'

DELETE FROM stock_movements WHERE id = 1
ERROR 1142 (42000) at line 1: DELETE command denied to user 'shop_app'@'localhost' for table `shop`.`stock_movements`
```

（輸出拿掉了用戶端印出的分隔線。）同一個帳號改商品名稱、新增商品、呼叫 `move_stock` 都正常，新增商品時如果想順便帶入庫存數字，也一樣會被拒絕。預存程序預設以建立者的權限執行，所以程序內部仍然可以改 `stock`。不過這一步要等所有入口都改完再上，不然舊功能會直接壞掉。

## 既有系統怎麼換過去

如果系統已經在跑，不用一次全改。第一步是找出所有改庫存的地方，從程式碼搜尋開始，例如：

```text
$ grep -rnEi "stock\s*(=|\+=|-=)|(increment|decrement)\(\s*'stock'" --include=*.php --include=*.cs --include=*.sql .
./sql/import_purchase.sql:1:UPDATE p SET p.stock = p.stock + i.qty FROM products p JOIN purchase_import i ON i.product_id = p.id;
./admin/product_edit.php:2:$sql = "UPDATE products SET name = ?, price = ?, stock = ? WHERE id = ?";
./admin/order_cancel.php:2:$product->stock += $line->qty;
./app/Http/Controllers/CheckoutController.php:3:DB::update('UPDATE products SET stock = stock - ? WHERE id = ?', [$qty, $id]);
./app/Console/CancelUnpaidOrders.php:2:DB::table('products')->where('id', $line->product_id)->increment('stock', $line->qty);
```

（這是對一個示範用的專案資料夾實際執行的結果，裡面的檔案只用來被搜尋，沒有執行。）搜尋一定會漏，例如欄位名稱是動態組出來的、用 ORM 整批寫入表單欄位的、資料庫觸發程序、有人定期手動跑的 SQL，所以後面的對帳不能省。整體順序大概是這樣：

1. **列出所有改庫存的入口。** 搜尋結果加上問人：誰會手動改庫存、有沒有定期匯入。
2. **盤點一次，寫成「期初」。** 每個商品一筆，數量是實點數。從這一刻起，流水帳加總就應該等於架上數量。
3. **把找到的入口一個一個改成呼叫 `move_stock`。** 先改量最大的（結帳、取消、進貨），後台直接改數字的功能改成「盤點調整」：輸入實點數，程式算出差額再記一筆。
4. **每晚對帳，跑一段時間。** 對帳一直是 0 差異，才代表入口真的都改完了；有差異就回頭找漏掉的地方。
5. **最後收權限。** 確認沒有漏網之魚，再把應用程式帳號的 `stock` 更新權限拿掉。

流水帳會一直長，但目前庫存讀的是快取欄位，查單一商品的歷史有 `(product_id, id)` 索引，一般規模的店不太需要擔心。資料量真的大到影響查詢時，再考慮每月結一次快照，那是另一個題目。

## 結論

庫存對不上不一定是程式寫錯，更常見的是「錯了之後查不出來」。只存結果的設計，等於每次異動都把證據擦掉。

改成流水帳之後，事情變成三層：

- **看得到：** 每一筆異動都有原因、單號、經手人，庫存卡一拉就知道差在哪裡。
- **擋得住：** 所有入口走同一個程序，唯一鍵擋重複寫入，權限擋繞過的程式。
- **對得上：** 每晚比對快取與流水帳、檢查業務規則，問題當天就浮出來，不用等盤點。

我放在 GitHub 上的公開作品 PESOrderSystem（水電材料批發訂單管理）也有庫存流水帳的設計；本文的示範是另外寫的簡化版本，方便單獨說明。

如果你的系統庫存也常對不上、又查不出是哪裡改的，問達工作室可以先幫你把所有改庫存的地方找出來，再一起決定流水帳要怎麼補上去。

> 本文的 SQL（舊設計重演、流水帳資料表、`move_stock` 預存程序、庫存卡、重複檢查、更正、唯一鍵、兩支對帳查詢、權限設定）都在 Ubuntu 24.04、MariaDB 10.11.14 用示範資料實際執行過，輸出與文中相同；表格輸出有的改成圖片重排，數字未更動。「失敗時兩邊都不寫」與「會提交外層交易」兩個行為也在同一環境實測過。`grep` 是對示範資料夾實際執行的，被搜尋的檔案沒有執行。MySQL 8 與 SQL Server 沒有實測：MySQL 8.0.16 以後才會檢查 `CHECK` 限制，SQL Server 的預存程序、錯誤處理與欄位權限寫法也不同，使用前請在自己的環境確認。
