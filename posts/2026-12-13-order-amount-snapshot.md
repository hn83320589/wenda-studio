---
title: 重跑 9 月月報，營業額比交給會計的少了 6 萬：訂單只存商品編號，金額每次用現在的價格重算
date: 2026-12-13
category: 資料庫
summary: 12 月重跑 9 月月報，營業額從 240,572 元變成 179,442 元，還少了 5 張訂單。原因是訂單明細只存商品編號和數量，金額每次查詢時才用商品表「現在的價格」重算；商品調價、下架刪除之後，舊訂單跟著變。這篇示範怎麼用當時的匯出檔找出原因，再把金額欄位改成成立當下就存好：DECIMAL 精度、稅額要不要存、捨入規則放哪裡，以及舊資料怎麼補。文中 SQL 都在 MariaDB 實際執行過。
---

12 月要整理年度資料，老闆在後台重跑了一次 9 月的月報：營業額 179,442 元、115 張訂單。

10 月初交給會計的那份，寫的是 240,572 元、120 張訂單。

同一個月份、同一個報表按鈕，差了 61,130 元，還少了 5 張訂單。後台沒有人改過 9 月的訂單，資料庫也沒有出錯紀錄。

這篇示範怎麼從這個差額找到原因，以及修正時要做的三個設計決定：哪些數字要在訂單成立當下存起來、金額欄位用什麼型別、捨入規則放在哪裡。最後是舊資料怎麼補回來。

以下的商店、商品、訂單編號、金額都是虛構的示範情境。文中的 SQL 在 Ubuntu 24.04、MariaDB 10.11.14 實際執行過，輸出與文中相同。示範資料是用固定亂數種子產生的 120 張 9 月訂單、224 行明細。

## 先看月報怎麼算

這套系統的訂單明細只有三個欄位：訂單、商品編號、數量。月報的查詢長這樣（節錄）：

```sql
-- 舊寫法：查詢當下用商品表的價格重算每一張訂單
WITH per_order AS (
  SELECT o.order_no, SUM(ROUND(p.price * i.qty)) AS subtotal
  FROM orders o
  JOIN order_items i ON i.order_id = o.id
  JOIN products p    ON p.id = i.product_id
  WHERE o.created_at >= '2026-09-01' AND o.created_at < '2026-10-01'
  GROUP BY o.order_no
)
SELECT COUNT(*) AS orders,
       SUM(subtotal) AS subtotal,
       SUM(ROUND(subtotal * (SELECT value FROM settings WHERE name = 'tax_rate'))) AS tax,
       SUM(subtotal + ROUND(subtotal * (SELECT value FROM settings WHERE name = 'tax_rate'))) AS total
FROM per_order;
```

單價從 `products` 來，稅率從 `settings` 來，兩個都是「查詢這一刻」的值。10 月初跑和 12 月跑，讀到的商品表如果不一樣，結果就不一樣：

```text
10 月初：orders 120  subtotal 229100  tax 11472  total 240572
12 月　：orders 115  subtotal 170880  tax  8562  total 179442
```

看到這裡已經可以猜到方向，但「猜到」不能拿去跟會計解釋。下一步是把差額拆清楚。

## 第一步：拿當時的匯出檔逐張比對

幸好 10 月初交給會計的不只是一個總數，還有一份逐張訂單的 CSV（訂單編號、小計、稅額）。把它匯進暫存表，和現在重算的結果逐張對：

```sql
CREATE TEMPORARY TABLE export_2026_09 (order_no VARCHAR(12) PRIMARY KEY, subtotal INT, tax INT);
LOAD DATA LOCAL INFILE 'export_2026-09.csv' INTO TABLE export_2026_09
  FIELDS TERMINATED BY ',' IGNORE 1 LINES;

WITH now_calc AS (
  SELECT o.order_no, SUM(ROUND(p.price * i.qty)) AS subtotal,
         COUNT(i.product_id) AS lines_all, COUNT(p.id) AS lines_found
  FROM orders o
  JOIN order_items i   ON i.order_id = o.id
  LEFT JOIN products p ON p.id = i.product_id
  WHERE o.created_at >= '2026-09-01' AND o.created_at < '2026-10-01'
  GROUP BY o.order_no
)
SELECT CASE
         WHEN n.lines_found = 0           THEN '整張不見（明細的商品都被刪了）'
         WHEN n.lines_found < n.lines_all THEN '少了明細（部分商品被刪了）'
         WHEN n.subtotal <> e.subtotal    THEN '金額不同（商品調過價）'
         ELSE '相同'
       END AS 狀況,
       COUNT(*) AS 張數, SUM(e.subtotal) AS 匯出小計, SUM(COALESCE(n.subtotal, 0)) AS 現在小計
FROM export_2026_09 e
JOIN now_calc n ON n.order_no = e.order_no
GROUP BY 1 ORDER BY 2 DESC;
```

重點是 `LEFT JOIN products`：原本的月報用 `JOIN`，商品被刪掉的明細會直接從結果消失，連「少了」都看不出來。改成 `LEFT JOIN` 再數 `COUNT(p.id)`，就能分出哪些明細找不到商品。

```figure caption="實際執行結果：120 張裡只有 37 張和當時的匯出檔相同；5 張整張不見，25 張少了明細，53 張金額變了" width="720"
<div style="font-family:var(--mono);font-size:13.5px;line-height:1.85;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD;margin-bottom:6px">10 月匯出檔 vs. 現在重算（9 月訂單 120 張）</div>
<div style="display:grid;grid-template-columns:1fr 70px 110px 110px;color:#8FA3AD"><span>狀況</span><span style="text-align:right">張數</span><span style="text-align:right">匯出小計</span><span style="text-align:right">現在小計</span></div>
<div style="display:grid;grid-template-columns:1fr 70px 110px 110px;background:rgba(201,134,31,.30);border-left:3px solid #E9B85C;margin:0 -12px;padding:0 9px"><span>金額不同（商品調過價）</span><span style="text-align:right">53</span><span style="text-align:right">71,385</span><span style="text-align:right;color:#fff;font-weight:700">73,865</span></div>
<div style="display:grid;grid-template-columns:1fr 70px 110px 110px;"><span>相同</span><span style="text-align:right">37</span><span style="text-align:right">66,435</span><span style="text-align:right">66,435</span></div>
<div style="display:grid;grid-template-columns:1fr 70px 110px 110px;background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px"><span>少了明細（部分商品被刪了）</span><span style="text-align:right">25</span><span style="text-align:right">79,760</span><span style="text-align:right;color:#fff;font-weight:700">30,580</span></div>
<div style="display:grid;grid-template-columns:1fr 70px 110px 110px;background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px"><span>整張不見（明細的商品都被刪了）</span><span style="text-align:right">5</span><span style="text-align:right">11,520</span><span style="text-align:right;color:#fff;font-weight:700">0</span></div>
</div>
```

對照後台的操作紀錄，兩件事都對得上：

- **11/15 季節限定禮盒下架，後台按的是「刪除」。** 商品表那一列不見了，9 月買過禮盒的 30 行明細在 `JOIN` 時全部消失。只買禮盒的 5 張訂單整張不見，另外 25 張少了那一行。
- **12/1 冷萃咖啡瓶、咖啡豆、馬克杯調價。** 9 月的訂單用 12 月的價格重算，53 張金額變高了。

「少了明細」那 25 張裡也有調過價的商品，所以它的差額不完全是刪除造成的。但兩組差額加起來（−11,520 − 49,180 + 2,480），剛好就是小計的差額 58,220 元。

同樣的問題不只出現在月報。顧客在會員中心看到的歷史訂單、客服重印的出貨單，用的都是同一種算法：顧客 9 月付了 95 元的冷萃咖啡瓶，現在點進去會看到 105 元。

## 順便檢查：金額欄位的型別

既然要動金額，先列出資料庫裡所有浮點數欄位：

```sql
SELECT table_name, column_name, column_type
FROM information_schema.columns
WHERE table_schema = 'shop' AND data_type IN ('float', 'double', 'real')
ORDER BY table_name;
```

```text
+------------+-------------+-------------+
| table_name | column_name | column_type |
+------------+-------------+-------------+
| products   | price       | float       |
| settings   | value       | float       |
+------------+-------------+-------------+
```

商品單價和稅率都是 `FLOAT`。稅率存的是 0.05，看看它實際上是多少：

```text
SELECT value, value = 0.05 AS equals_005, value * 1250 AS x1250, ROUND(value * 1250) AS tax
FROM settings WHERE name = 'tax_rate';
+-------+------------+--------------------+------+
| value | equals_005 | x1250              | tax  |
+-------+------------+--------------------+------+
|  0.05 |          0 | 62.500000931322575 |   63 |
+-------+------------+--------------------+------+
```

畫面上是 0.05，和 0.05 比較卻不相等。`FLOAT` 是 4 bytes 的二進位浮點數，存不精確 0.05，實際的值比 0.05 大一點點，所以小計 1,250 元的稅額 62.5 被算成 62.5000009，四捨五入成 63。這次誤差剛好往上偏，結果看起來正常；但同一台 MariaDB 上 `ROUND(62.5e0)` 的結果是 62（浮點數剛好 .5 時往偶數捨），哪天誤差的方向不一樣，結果就不一樣。昨天那篇[月結匯出少了 154 元](https://hn83320589.github.io/wenda-studio/blog/money-rounding-double/)談的是同一類問題發生在程式裡，資料庫這一側的解法一樣：金額和比率都改用 `DECIMAL`。

## 修正時的三個設計決定

```figure caption="舊設計每次查詢都用「現在的」價格與稅率重算；新設計在下單時算一次，結果和用到的規則一起存在訂單上" width="760"
<div style="font-family:var(--sans);color:#1B2B3A;display:flex;gap:16px;align-items:flex-start"><div style="flex:1;background:#F6EEEC;border:1px solid #E3CFCB;border-radius:8px;padding:14px"><div style="font-weight:700;color:#B03A2E;text-align:center;margin-bottom:10px">舊設計：每次查詢時重算</div><div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px"><div style="border:1.5px solid #2E7D73;background:#DCE9E6;border-radius:6px;padding:8px 10px;text-align:center;font-size:14px;line-height:1.5">訂單明細<br>商品編號<br>數量</div><div style="border:1.5px solid #2E7D73;background:#DCE9E6;border-radius:6px;padding:8px 10px;text-align:center;font-size:14px;line-height:1.5">商品表<br><b style="color:#B03A2E">現在的</b>價格</div><div style="border:1.5px solid #2E7D73;background:#DCE9E6;border-radius:6px;padding:8px 10px;text-align:center;font-size:14px;line-height:1.5">設定表<br><b style="color:#B03A2E">現在的</b>稅率</div></div><div style="text-align:center;color:#2E7D73;font-size:18px;line-height:1.3">↓</div><div style="border:1.5px solid #B03A2E;background:#fff;border-radius:6px;padding:8px 10px;text-align:center;font-size:14px;line-height:1.5">月報、訂單查詢、重印<br><span style="font-size:12.5px;color:#B03A2E">每次跑的結果都可能不同</span></div></div><div style="flex:1;background:#EEF4F1;border:1px solid #C9DDD5;border-radius:8px;padding:14px"><div style="font-weight:700;color:#2E7D73;text-align:center;margin-bottom:10px">新設計：成立當下算一次並存下來</div><div style="display:grid;grid-template-columns:1fr 1fr;gap:8px"><div style="border:1.5px solid #2E7D73;background:#DCE9E6;border-radius:6px;padding:8px 10px;text-align:center;font-size:14px;line-height:1.5">商品表<br>下單當下的價格</div><div style="border:1.5px solid #2E7D73;background:#DCE9E6;border-radius:6px;padding:8px 10px;text-align:center;font-size:14px;line-height:1.5">計算規則表<br>稅率、捨入方式</div></div><div style="text-align:center;color:#2E7D73;font-size:18px;line-height:1.3">↓</div><div style="border:1.5px solid #2E7D73;background:#DCE9E6;border-radius:6px;padding:8px 10px;text-align:center;font-size:14px;line-height:1.5">place_order<br>唯一的計算位置</div><div style="text-align:center;color:#2E7D73;font-size:18px;line-height:1.3">↓</div><div style="border:1.5px solid #2E7D73;background:#DCE9E6;border-radius:6px;padding:8px 10px;text-align:center;font-size:14px;line-height:1.5">訂單與明細<br>單價、每行金額、稅額、總額、規則版本</div><div style="text-align:center;color:#2E7D73;font-size:18px;line-height:1.3">↓</div><div style="border:1.5px solid #2E7D73;background:#fff;border-radius:6px;padding:8px 10px;text-align:center;font-size:14px;line-height:1.5">月報、訂單查詢、重印<br><span style="font-size:12.5px;color:#2E7D73">只讀存好的金額</span></div></div></div>
```

### 決定一：成立當下的數字，存在訂單上

會變的東西（商品價格、品名、稅率、折扣規則），在訂單成立時複製一份到訂單上。算出來的結果（每行金額、小計、稅額、總額）也存下來。

「稅額要存還是每次算」的答案是：**存。** 稅額是當時開給顧客、報給會計的數字，之後稅率或規則改了，舊訂單也不該跟著變。重算只用在檢查：用訂單上記錄的稅率和規則再算一次，和存下來的值比對，不一致就是有地方出錯（後面有這支檢查）。

商品表本身也要改：下架改成 `is_active = 0`，不刪資料，並在明細加上外鍵，讓「刪除」直接被資料庫擋下來。

### 決定二：金額和比率用 DECIMAL，並寫明幣別

- **金額 `DECIMAL(12,2)`。** 整數部分 10 位、小數 2 位。新台幣目前用不到小數，但留兩位，之後有外幣或分攤運費時不用改欄位。
- **比率 `DECIMAL(5,4)`。** 稅率、折扣率這類 0.0500、0.8800 的數字。
- **幣別 `CHAR(3)`。** 存 `TWD`、`USD` 這類代碼。金額欄位本身不知道自己是哪一種貨幣。

`DECIMAL` 還有一個要注意的地方：小數位數超過欄位定義時，MariaDB 不會報錯，會自己捨入並只留下一個 Note：

```text
INSERT INTO t VALUES (12.345), (12.355);   -- amount DECIMAL(12,2)
SHOW WARNINGS;
+-------+------+---------------------------------------------+
| Level | Code | Message                                     |
+-------+------+---------------------------------------------+
| Note  | 1265 | Data truncated for column 'amount' at row 1 |
| Note  | 1265 | Data truncated for column 'amount' at row 2 |
+-------+------+---------------------------------------------+
SELECT amount FROM t;   -- 12.35、12.36
```

在預設的 `STRICT_TRANS_TABLES` 模式下也一樣。所以捨入要在寫入前自己明確做好，不要讓資料庫默默替你決定。

### 決定三：捨入規則只放一個地方，並記在訂單上

計算集中在一個地方：可以是程式裡的一個函式，這篇用預存程序示範。訂單上再記一個 `pricing_rule`，寫明這張訂單是用哪一版規則算的；規則的內容放在 `pricing_rules` 表裡，用文字寫清楚。之後規則改了，就新增一版，舊訂單仍然指向舊的那一版。

把三個決定放進資料表，前後對照：

```figure caption="舊設計與新設計的訂單欄位對照：新設計把下單當下的單價、品名、稅率、計算結果和規則版本都存在訂單上" width="720"
<div style="font-family:var(--sans);color:#1B2B3A;padding:4px 0">
<table style="border-collapse:collapse;width:100%;font-size:14px;text-align:left">
<thead>
<tr style="background:#1B2B3A;color:#fff">
<th style="background:#1B2B3A;color:#fff;padding:9px 10px">資料</th><th style="background:#1B2B3A;color:#fff;padding:9px 10px">舊設計</th><th style="background:#1B2B3A;color:#fff;padding:9px 10px">新設計</th>
</tr>
</thead>
<tbody>
<tr style="border-bottom:1px solid #DCE3E6"><td style="padding:8px 10px">單價、品名</td><td style="padding:8px 10px;background:#F6DAD6;color:#B03A2E">查詢時 JOIN 商品表</td><td style="padding:8px 10px;background:#E3F0E6;font-family:var(--mono)">unit_price DECIMAL(12,2)<br>product_name</td></tr>
<tr style="border-bottom:1px solid #DCE3E6"><td style="padding:8px 10px">每行金額、小計</td><td style="padding:8px 10px;background:#F6DAD6;color:#B03A2E">查詢時重算</td><td style="padding:8px 10px;background:#E3F0E6;font-family:var(--mono)">line_amount、subtotal</td></tr>
<tr style="border-bottom:1px solid #DCE3E6"><td style="padding:8px 10px">稅率</td><td style="padding:8px 10px;background:#F6DAD6;color:#B03A2E">設定表的 FLOAT</td><td style="padding:8px 10px;background:#E3F0E6;font-family:var(--mono)">tax_rate DECIMAL(5,4)</td></tr>
<tr style="border-bottom:1px solid #DCE3E6"><td style="padding:8px 10px">稅額、總額</td><td style="padding:8px 10px;background:#F6DAD6;color:#B03A2E">查詢時重算</td><td style="padding:8px 10px;background:#E3F0E6;font-family:var(--mono)">tax_amount、total<br>CHECK (total = subtotal + tax_amount)</td></tr>
<tr style="border-bottom:1px solid #DCE3E6"><td style="padding:8px 10px">幣別</td><td style="padding:8px 10px;background:#F6DAD6;color:#B03A2E">沒有</td><td style="padding:8px 10px;background:#E3F0E6;font-family:var(--mono)">currency CHAR(3)</td></tr>
<tr style="border-bottom:1px solid #DCE3E6"><td style="padding:8px 10px">計算規則</td><td style="padding:8px 10px;background:#F6DAD6;color:#B03A2E">散在各個查詢裡</td><td style="padding:8px 10px;background:#E3F0E6;font-family:var(--mono)">pricing_rule → pricing_rules</td></tr>
<tr><td style="padding:8px 10px">商品下架</td><td style="padding:8px 10px;background:#F6DAD6;color:#B03A2E">刪除，明細失去對象</td><td style="padding:8px 10px;background:#E3F0E6;font-family:var(--mono)">is_active = 0<br>明細有外鍵，刪除會被擋</td></tr>
</tbody>
</table>
</div>
```

## 新的資料表與下單程序

新設計建在另一個資料庫 `shop2` 示範，所以後面的錯誤訊息會出現 `shop2`。資料表（節錄主要欄位）：

```sql
CREATE TABLE products (
  id        INT PRIMARY KEY,
  name      VARCHAR(40)   NOT NULL,
  price     DECIMAL(12,2) NOT NULL,
  is_active TINYINT(1)    NOT NULL DEFAULT 1       -- 下架改這個旗標，不刪資料
);

CREATE TABLE orders (
  id            INT PRIMARY KEY AUTO_INCREMENT,
  order_no      VARCHAR(12)   NOT NULL UNIQUE,
  created_at    DATETIME      NOT NULL,
  currency      CHAR(3)       NOT NULL DEFAULT 'TWD',
  subtotal      DECIMAL(12,2) NOT NULL,
  tax_rate      DECIMAL(5,4)  NOT NULL,             -- 成立當下的稅率，例如 0.0500
  tax_amount    DECIMAL(12,2) NOT NULL,
  total         DECIMAL(12,2) NOT NULL,
  pricing_rule  VARCHAR(30)   NOT NULL,             -- 用哪一版計算規則算的
  amount_source VARCHAR(30)   NOT NULL DEFAULT 'order',  -- order：成立當下；其他：事後回填的來源
  CONSTRAINT chk_total CHECK (total = subtotal + tax_amount)
);

CREATE TABLE order_items (
  order_id     INT           NOT NULL,
  line_no      SMALLINT      NOT NULL,
  product_id   INT           NOT NULL,
  product_name VARCHAR(40)   NOT NULL,              -- 成立當下的品名
  unit_price   DECIMAL(12,2) NOT NULL,              -- 成立當下的單價
  qty          INT           NOT NULL,
  line_amount  DECIMAL(12,2) NOT NULL,
  PRIMARY KEY (order_id, line_no),
  FOREIGN KEY (order_id)   REFERENCES orders(id),
  FOREIGN KEY (product_id) REFERENCES products(id)
);

CREATE TABLE pricing_rules (
  code        VARCHAR(30) PRIMARY KEY,
  tax_rate    DECIMAL(5,4) NOT NULL,
  description VARCHAR(200) NOT NULL
);
INSERT INTO pricing_rules VALUES
  ('2026-v1', 0.0500, '每行單價×數量四捨五入到元；稅額＝小計×稅率，四捨五入到元');
```

示範用的稅額是「小計 × 稅率」外加，實際的稅額計算方式（內含或外加、在哪一層捨入）請和會計確認後再寫進規則。

下單程序的核心是兩段：單價和品名從商品表「複製」進明細，每行金額在同一個地方捨入；`DECIMAL` 之間的運算是精確的，`ROUND(x, 0)` 遇到剛好 .5 會往遠離 0 的方向進位（節錄，完整程序另外包了交易與錯誤處理）：

```sql
INSERT INTO order_items (order_id, line_no, product_id, product_name, unit_price, qty, line_amount)
SELECT v_order_id, j.line_no, p.id, p.name, p.price, j.qty,
       ROUND(p.price * j.qty, 0)
FROM JSON_TABLE(p_items, '$[*]' COLUMNS (
       line_no    FOR ORDINALITY,
       product_id INT PATH '$.product_id',
       qty        INT PATH '$.qty')) AS j
JOIN products p ON p.id = j.product_id AND p.is_active = 1;

IF ROW_COUNT() <> JSON_LENGTH(p_items) THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '有商品不存在或已下架';
END IF;

SELECT SUM(line_amount) INTO v_subtotal FROM order_items WHERE order_id = v_order_id;
UPDATE orders
   SET subtotal   = v_subtotal,
       tax_amount = ROUND(v_subtotal * v_rate, 0),
       total      = v_subtotal + ROUND(v_subtotal * v_rate, 0)
 WHERE id = v_order_id;
```

下一張訂單，再把咖啡豆調價，看訂單會不會跟著變：

```text
CALL place_order('S12-0001', '[{"product_id":2,"qty":3},{"product_id":4,"qty":1}]');
+----------+----------+----------+------------+--------+--------------+
| order_no | subtotal | tax_rate | tax_amount | total  | pricing_rule |
+----------+----------+----------+------------+--------+--------------+
| S12-0001 |   765.00 |   0.0500 |      38.00 | 803.00 | 2026-v1      |
+----------+----------+----------+------------+--------+--------------+

UPDATE products SET price = 480 WHERE id = 4;   -- 隔週咖啡豆再調價
+---------+------------------+------------+-----+-------------+--------------+
| line_no | product_name     | unit_price | qty | line_amount | 現在售價     |
+---------+------------------+------------+-----+-------------+--------------+
|       1 | 冷萃咖啡瓶       |     105.00 |   3 |      315.00 |       105.00 |
|       2 | 咖啡豆 半磅      |     450.00 |   1 |      450.00 |       480.00 |
+---------+------------------+------------+-----+-------------+--------------+
```

明細仍然是下單時的 450 元。再試三種會出錯的操作，都會被資料庫擋下來：

```text
DELETE FROM products WHERE id = 4;
ERROR 1451 (23000): Cannot delete or update a parent row: a foreign key constraint fails
(`shop2`.`order_items`, CONSTRAINT `order_items_ibfk_2` FOREIGN KEY (`product_id`) REFERENCES `products` (`id`))

CALL place_order('S12-0002', '[{"product_id":1,"qty":1},{"product_id":7,"qty":1}]');   -- 7 號已下架
ERROR 1644 (45000): 有商品不存在或已下架

UPDATE orders SET total = 800 WHERE order_no = 'S12-0001';
ERROR 4025 (23000): CONSTRAINT `chk_total` failed for `shop2`.`orders`
```

第二個錯誤發生時，整張訂單都不會寫入，交易會整個回滾。`CHECK` 擋的是「總額和小計、稅額對不上」這種最基本的不一致，不能取代下面的每日檢查。

## 舊資料怎麼補回來

新的欄位只對新訂單有用，9 月的訂單還是要補。關鍵是：**補進去的單價，要是當時的單價，而且要能證明。**

這個示範裡有兩份資料可以用：11/1 的資料庫備份（在禮盒刪除和 12 月調價之前），以及 10 月交給會計的匯出檔。做法是用備份裡的商品表補單價，再拿匯出檔逐張驗證：

```mermaid caption="回填舊訂單的流程：用備份的單價重算，再和當時的匯出檔逐張比對；對不上的訂單不硬補，改用匯出檔的金額並記下來源"
flowchart TB
    A["從 11/1 備份還原商品表<br/>到另一個資料庫"] --> B["已刪除的商品補回商品表<br/>標記 is_active = 0"]
    B --> C["9 月訂單寫進新表<br/>單價、品名用備份的值"]
    C --> D["用規則 2026-v1 重算<br/>每行金額、小計、稅額"]
    D --> E{"和 10 月匯出檔<br/>逐張相同？"}
    E -- "相同" --> F["標記來源<br/>amount_source<br/>= backup-1101"]
    E -- "不同" --> G["改用匯出檔的金額<br/>amount_source 記下來源<br/>列入待確認清單"]
    F --> H["新月報只讀訂單上的金額"]
    G --> H
```

回填後的比對結果：

```text
+-----------+--------------+--------+--------------+--------------+
| 訂單數    | 完全相同     | 不同   | 回填合計     | 匯出合計     |
+-----------+--------------+--------+--------------+--------------+
|       120 |          120 |      0 |    240572.00 |       240572 |
+-----------+--------------+--------+--------------+--------------+
```

120 張全部相同，回填合計 240,572 元，和 10 月交給會計的一致。新的月報不再 `JOIN` 商品表，只讀訂單上存好的金額：

```sql
SELECT COUNT(*) AS orders, SUM(subtotal) AS subtotal, SUM(tax_amount) AS tax, SUM(total) AS total
FROM orders
WHERE created_at >= '2026-09-01' AND created_at < '2026-10-01';
```

```text
+--------+-----------+----------+-----------+
| orders | subtotal  | tax      | total     |
+--------+-----------+----------+-----------+
|    120 | 229100.00 | 11472.00 | 240572.00 |
+--------+-----------+----------+-----------+
```

這個示範剛好有備份、有逐張的匯出檔，所以補得回來。如果兩樣都沒有，就只能找其他來源（收據存根、金流平台的交易紀錄），補不到的訂單要在 `amount_source` 標出來，讓之後看報表的人知道哪些數字是推回來的。

## 每天跑一次的一致性檢查

金額存下來之後，多了一種可能：有人直接改了資料庫裡的某個數字。用訂單上記錄的稅率和規則重算一次，和存下來的值比對：

```sql
SELECT o.order_no,
       o.subtotal,   x.items_sum,
       o.tax_amount, ROUND(o.subtotal * o.tax_rate, 0) AS tax_recalc,
       x.bad_lines
FROM orders o
JOIN (SELECT order_id,
             SUM(line_amount) AS items_sum,
             SUM(line_amount <> ROUND(unit_price * qty, 0)) AS bad_lines
      FROM order_items GROUP BY order_id) x ON x.order_id = o.id
WHERE o.subtotal <> x.items_sum
   OR o.tax_amount <> ROUND(o.subtotal * o.tax_rate, 0)
   OR x.bad_lines > 0;
```

正常時沒有任何結果。示範把 S12-0001 第 2 行的金額直接改成 440 元，再跑一次：

```text
+----------+----------+-----------+------------+------------+-----------+
| order_no | subtotal | items_sum | tax_amount | tax_recalc | bad_lines |
+----------+----------+-----------+------------+------------+-----------+
| S12-0001 |   765.00 |    755.00 |      38.00 |         38 |         1 |
+----------+----------+-----------+------------+------------+-----------+
```

小計和明細加總對不上，而且有 1 行的金額和「單價 × 數量」不同，直接指到被改的那一行。這支查詢只寫了規則 `2026-v1` 的算法；之後新增規則版本時，檢查也要跟著依 `pricing_rule` 分開算。

## 結論

這次的 6 萬元差額，沒有任何一筆訂單被改過，是「金額每次用現在的價格重算」這個設計，碰上了調價和刪除商品：

- **查差額先找當時的輸出。** 逐張的匯出檔比總數有用得多；原本的 `JOIN` 換成 `LEFT JOIN`，被刪掉的明細才看得到。
- **成立當下的數字存在訂單上。** 單價、品名、稅率、每行金額、稅額、總額都存；重算只用來檢查。
- **金額與比率用 `DECIMAL`，並寫明幣別。** `FLOAT` 的 0.05 和 0.05 不相等；`DECIMAL` 多出的小數會被默默捨入，捨入要自己先做。
- **捨入規則只放一個地方，訂單記下用的是哪一版。**
- **商品下架用旗標，明細加外鍵。** 讓資料庫擋住「刪掉就連帶改變歷史」的操作。
- **補舊資料要能驗證。** 用備份補、用當時的匯出檔對，補不到的標出來源。

如果你的系統也有「同一份報表，不同時間跑出來不一樣」的情況，問達工作室可以先拿當時留下的輸出逐筆比對，找出是哪些資料在背後變了，再決定資料表要怎麼改、舊資料怎麼補。

> 本文的 SQL（舊月報、匯出檔比對、浮點數欄位清單與 `FLOAT` 稅率的比較、新資料表、`place_order` 預存程序、調價後的明細查詢、外鍵與 `CHECK` 的錯誤、`DECIMAL` 超出小數位數的 Note（暫存表與 InnoDB 資料表都測過）、回填與驗證、新月報、一致性檢查）都在 Ubuntu 24.04、MariaDB 10.11.14 實際執行過，輸出與文中相同；錯誤訊息省略了 mariadb 用戶端加上的「at line N」，過長的一行有換行，比對結果圖是把終端機輸出重排成圖片並加上千分位，數字未更動。示範資料由 Python 程式用固定亂數種子產生；`place_order` 是節錄，完整程序另外包含交易、取得稅率與建立訂單主檔。新舊設計示意圖與欄位對照圖是設計整理，不是執行結果。稅額的計算方式是示範用的外加稅，實際規則需與會計確認。
