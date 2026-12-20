---
title: 開發機跑 migration 一切正常，正式機卡在第三句、down 也回不去：沒有 QA 的小團隊，上線前 30 分鐘先測「做了就回不去」的事
date: 2026-12-20
category: 測試
summary: 小團隊沒有專職測試人員，上線前的時間通常都花在測新功能，真正出事的卻常是資料庫 migration。這篇用一個示範情境重現：開發機 50 筆資料演練 up、down 都通過，正式資料的副本卻在第三句失敗、down 也失敗，4,037 支電話已經被改寫。接著用「出錯回得去嗎、影響多少人」排出上線前 30 分鐘的檢查順序，附一支在正式資料副本上演練 up 與 down 的腳本。文中 bash 與 SQL 都在 MariaDB 實際執行過。
---

週五晚上九點，一個小型網購系統要上線「手機號碼驗證」。團隊兩位工程師，沒有專職測試人員。新功能在開發機上測了三天，簡訊驗證碼、重送、逾時都試過；資料庫的 migration 也在開發機跑過 up 和 down，都沒問題。

正式機一跑 migration，第三句就停了：

```text
ERROR 1062 (23000) at line 3: Duplicate entry '0955259919' for key 'uq_phone'
```

工程師想先退回去，跑 down，第一句又停了；想重跑 up，這次第一句就報「欄位已經存在」。會員表停在一個「改了一半」的狀態：新欄位加上去了，4,037 支電話裡的「-」已經被拿掉，唯一索引沒建起來。原本的電話長什麼樣子，沒有地方查得回來。

新功能本身一個 bug 都沒有。出事的是那份在開發機上「測過」的 migration。這篇用這個情境說明兩件事：上線前時間不夠的時候，先測哪些；以及最該先測的 migration，怎麼在 10 分鐘內演練完。

以下的系統名稱、會員資料與時間都是虛構的示範情境。文中的 bash 與 SQL 都在 Ubuntu 24.04、MariaDB 10.11.14 實際執行過，輸出與文中相同。

## 開發機為什麼測不出來

這次的 migration 長這樣：

```sql
-- v1/up.sql
ALTER TABLE members ADD COLUMN phone_verified TINYINT NOT NULL DEFAULT 0;
UPDATE members SET phone = REPLACE(phone, '-', '');
ALTER TABLE members ADD UNIQUE KEY uq_phone (phone);

-- v1/down.sql
ALTER TABLE members DROP INDEX uq_phone;
ALTER TABLE members DROP COLUMN phone_verified;
```

意思是：加一個「電話已驗證」欄位，把電話統一成不含「-」的格式，再規定電話不能重複，避免同一支手機驗證兩個帳號。

開發機上的會員是工程師自己產生的 50 筆測試資料，格式整齊、沒有重複。正式機有 12 萬筆，是好幾年來會員自己填的：大約每 30 筆就有一筆寫成 `0912-345-678`，還有 37 位會員用「有 -」和「沒有 -」各註冊過一次。去掉「-」之後，這 37 組就重複了，唯一索引建不起來。

更麻煩的是失敗之後的狀態。MySQL 與 MariaDB 的 `ALTER TABLE` 會隱含提交（implicit commit）：每一句 DDL 執行前後都會先把交易提交掉，所以就算把整份 migration 包在 `START TRANSACTION` 和 `ROLLBACK` 之間，前面已經跑完的也收不回來。在正式資料的副本上試一次：

```sql
START TRANSACTION;
ALTER TABLE members ADD COLUMN phone_verified TINYINT NOT NULL DEFAULT 0;
UPDATE members SET phone = REPLACE(phone, '-', '');
ALTER TABLE members ADD UNIQUE KEY uq_phone (phone);
ROLLBACK;
```

```text
ERROR 1062 (23000) at line 4: Duplicate entry '0955259919' for key 'uq_phone'
欄位還在
1
還有幾筆帶有減號
0
```

（用 `mariadb --force` 執行，讓出錯後還會繼續跑到 `ROLLBACK` 和最後的兩個查詢。）`ROLLBACK` 之後，欄位還在，帶「-」的電話一筆都不剩。PostgreSQL 和 SQL Server 的大多數 DDL 可以包在交易裡一起退回，這一點本文沒有在這兩種資料庫實際執行；用 MySQL／MariaDB 的系統，要當成「每一句都會直接生效」來規劃。

所以這份 migration 有兩個問題，開發機都測不出來：**資料不像正式資料**，檢查不到重複；**down 沒有對應 up 做的每一件事**，`UPDATE` 改掉的原值沒有存下來，也就沒有東西可以還原。開發機上沒有帶「-」的電話，`UPDATE` 等於什麼都沒改，down 之後當然「回到原狀」。

## 30 分鐘要排順序：先問「出錯回得去嗎」

沒有 QA 的小團隊，上線前的測試時間通常都花在新功能上，因為那是這次寫的東西、最有感覺。但新功能出錯，多半換回舊版程式就好；真正讓人熬夜的，是做了就收不回來的事。

所以排順序時，對這次上線的每一項改動問兩個問題：

1. **出錯之後回得去嗎？** 改資料、改結構、寄出去的信和簡訊、扣過的款，都回不去，或者要花很大力氣才回得去。只改程式邏輯和畫面的，換回舊版就好。
2. **影響多少人？** 登入、下單、付款這種每個人都會走的路，比只有後台某個人會用的報表優先。

```mermaid caption="上線前的檢查順序：先找出回不去的改動，再看影響多少人；最後把回滾步驟寫下來"
flowchart TB
    A["列出這次上線<br/>改了哪些東西"] --> B{"出錯之後<br/>回得去嗎？"}
    B -->|"回不去<br/>改資料、改結構<br/>對外寄送、扣款"| C["第一優先<br/>用正式資料的副本演練"]
    B -->|"換回舊版程式就好"| D{"影響多少人？"}
    D -->|"每個人都會走<br/>登入、下單、付款"| E["第二優先<br/>主流程各走一次"]
    D -->|"部分人、部分畫面"| F["最後<br/>新功能細節與畫面"]
    C --> G["寫下回滾步驟<br/>與觸發條件"]
    E --> G
    F --> G
```

照這個順序，這次上線要先測的是 migration，再來是上線後 24 小時內會跑的排程（例如夜裡寄生日優惠簡訊的批次，會讀到剛改過的電話欄位），然後是主流程，新功能本身反而排在後面：它已經被測了三天，是這次上線裡最不缺測試的部分。

## 第一優先：在正式資料的副本上演練 up 和 down

做法很單純：上線前一天，把最近一次的正式備份還原到一台測試資料庫（還原步驟可以參考[〈備份每天都顯示成功，要還原時才發現只有一張表〉](https://hn83320589.github.io/wenda-studio/blog/backup-restore-drill/)），然後在上面把這次的 migration 完整跑一次：

1. 記下每張表的結構與資料 checksum
2. 跑事前檢查（有的話），不通過就停，什麼都不改
3. 跑 up，記時間；再跑 down
4. 再記一次結構與 checksum，和第 1 步比對：down 之後有沒有真的回到原狀

下面這支腳本做的就是這四步：

```bash
#!/usr/bin/env bash
# 在「正式資料的副本」上演練一次 migration：
# 事前檢查 → up → down → 比對結構與資料是否回到原狀
# 用法：./preflight.sh <資料庫> <migration 資料夾>
set -u
DB=$1; M=$2
q() { mariadb -N -B "$DB" -e "$1"; }

snapshot() {   # 每張表的結構與 checksum，用來判斷「回到原狀了嗎」
  for t in $(q "SHOW TABLES"); do
    echo "表 $t 結構 $(q "SHOW CREATE TABLE \`$t\`" | cut -f2 | sed 's/ AUTO_INCREMENT=[0-9]*//' | md5sum | cut -c1-8)"
    echo "表 $t 資料 $(q "CHECKSUM TABLE \`$t\`" | cut -f2)"
  done
}

run() {        # 執行一個 SQL 檔，印出秒數；失敗時印出第幾行、什麼錯
  local start=$(date +%s.%N) err
  if err=$(mariadb "$DB" < "$1" 2>&1); then
    printf '  %-8s 成功  %.1f 秒\n' "$2" "$(echo "$(date +%s.%N) - $start" | bc)"
  else
    printf '  %-8s 失敗  %s\n' "$2" "$(echo "$err" | grep '^ERROR')"; return 1
  fi
}

echo "■ $M 在 $DB 演練（$(q "SELECT COUNT(*) FROM members") 位會員）"
snapshot > /tmp/before.txt

if [ -f "$M/check.sql" ]; then           # 事前檢查：每一列「說明<TAB>筆數」，筆數要是 0
  bad=$(mariadb -N -B "$DB" < "$M/check.sql" | awk -F'\t' '$2 > 0 {print $1 " " $2}')
  if [ -n "$bad" ]; then
    echo "  事前檢查 不通過：$bad"
    snapshot | diff -q /tmp/before.txt - > /dev/null && echo "  結果     擋下，沒有改到任何東西"
    exit 1
  fi
  echo "  事前檢查 通過"
fi

run "$M/up.sql" "up"
up_ok=$?
run "$M/down.sql" "down"

snapshot > /tmp/after.txt
if diff -q /tmp/before.txt /tmp/after.txt > /dev/null; then
  [ $up_ok -eq 0 ] && echo "  結果     通過：down 之後結構與資料都回到原狀" \
                   || echo "  結果     up 失敗，但沒有留下變更"
else
  echo "  結果     回不去，和演練前不同的地方："
  diff /tmp/before.txt /tmp/after.txt | grep '^[<>]' | awk '{print "           " $3 " 的" $4 "不同"}' | sort -u
  exit 1
fi
```

`SHOW CREATE TABLE` 去掉 `AUTO_INCREMENT=` 之後取雜湊，比的是結構；`CHECKSUM TABLE` 比的是整張表的資料。腳本裡的會員數查詢寫死了 `members` 表，用在別的系統要改掉。同一份 v1 migration，在開發機和正式資料的副本各跑一次：

```figure caption="實際執行結果：同一份 migration，開發機 50 筆全部通過；正式資料的副本 up 失敗、down 也失敗，結構和資料都回不去" width="720"
<div style="font-family:var(--mono);font-size:13.5px;line-height:1.85;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD">$ ./preflight.sh dev_db v1</div>
<div style="color:#fff">■ v1 在 dev_db 演練（50 位會員）</div>
<div>&nbsp;&nbsp;up&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;成功&nbsp;&nbsp;0.0 秒</div>
<div>&nbsp;&nbsp;down&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;成功&nbsp;&nbsp;0.0 秒</div>
<div style="border-left:3px solid #2F7F78;margin:0 -12px 12px;padding:0 9px;">&nbsp;&nbsp;結果&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;通過：down 之後結構與資料都回到原狀</div>
<div style="color:#8FA3AD">$ ./preflight.sh prod_copy v1</div>
<div style="color:#fff">■ v1 在 prod_copy 演練（120037 位會員）</div>
<div style="border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;">&nbsp;&nbsp;up&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;失敗&nbsp;&nbsp;ERROR 1062 (23000) at line 3:<br>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Duplicate entry '0955259919' for key 'uq_phone'</div>
<div style="border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;">&nbsp;&nbsp;down&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;失敗&nbsp;&nbsp;ERROR 1091 (42000) at line 1:<br>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Can't DROP INDEX `uq_phone`; check that it exists</div>
<div style="border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;">&nbsp;&nbsp;結果&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;回不去，和演練前不同的地方：<br>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;members 的結構不同<br>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;members 的資料不同</div>
</div>
```

開發機那一次的「通過」不是假的，down 之後確實回到原狀；只是它的資料裡沒有任何一筆會被 `UPDATE` 改到。正式資料的副本把三件事一次攤開：up 停在第三句、down 停在第一句（索引根本沒建起來）、會員表的結構和資料都和演練前不同。

這些在週五晚上九點才發現，和在前一天的測試庫上發現，處理起來是兩回事。

## 改法：把回不去的拆開，檢查不過的先不上

v1 把三件性質不同的事塞在一起：加欄位（回得去）、改寫資料（回不去）、加唯一索引（可能失敗）。拆成兩份：

```sql
-- v2a/up.sql：先把要改的原值存起來，down 才回得去
CREATE TABLE members_phone_bak AS
  SELECT id, phone FROM members WHERE phone LIKE '%-%';
UPDATE members SET phone = REPLACE(phone, '-', '') WHERE phone LIKE '%-%';
ALTER TABLE members ADD COLUMN phone_verified TINYINT NOT NULL DEFAULT 0;

-- v2a/down.sql
ALTER TABLE members DROP COLUMN phone_verified;
-- 只還原上線後沒被改過的電話，避免蓋掉會員自己改的新號碼
UPDATE members m JOIN members_phone_bak b ON b.id = m.id
   SET m.phone = b.phone
 WHERE m.phone = REPLACE(b.phone, '-', '');
DROP TABLE members_phone_bak;
```

```sql
-- v2b/check.sql：筆數不是 0 就不准跑 up
SELECT '去掉 - 之後重複的電話（組）', COUNT(*) FROM
  (SELECT REPLACE(phone, '-', '') AS p FROM members GROUP BY p HAVING COUNT(*) > 1) d;

-- v2b/up.sql
ALTER TABLE members ADD UNIQUE KEY uq_phone (phone);

-- v2b/down.sql
ALTER TABLE members DROP INDEX uq_phone;
```

v2a 的 down 多了一個條件：只還原「目前的值還是當初轉換結果」的電話。上線之後如果有會員自己改了號碼，down 不會把它蓋回舊號碼。這一點也在副本上試過：跑完 v2a 的 up，把 #30 會員的電話改成 `0987000111`，再跑 down，#30 保留新號碼，沒被改過的 #60 還原成原本的 `0900-475-140`。

同一份正式資料的副本，重新還原後再演練一次：

```figure caption="實際執行結果：v2a 在正式資料的副本上 up、down 都通過並回到原狀；v2b 的事前檢查找到 37 組重複，在 up 之前就擋下" width="720"
<div style="font-family:var(--mono);font-size:13.5px;line-height:1.85;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD">$ ./preflight.sh prod_copy v2a</div>
<div style="color:#fff">■ v2a 在 prod_copy 演練（120037 位會員）</div>
<div>&nbsp;&nbsp;up&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;成功&nbsp;&nbsp;0.1 秒</div>
<div>&nbsp;&nbsp;down&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;成功&nbsp;&nbsp;0.0 秒</div>
<div style="border-left:3px solid #2F7F78;margin:0 -12px 12px;padding:0 9px;">&nbsp;&nbsp;結果&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;通過：down 之後結構與資料都回到原狀</div>
<div style="color:#8FA3AD">$ ./preflight.sh prod_copy v2b</div>
<div style="color:#fff">■ v2b 在 prod_copy 演練（120037 位會員）</div>
<div style="border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;">&nbsp;&nbsp;事前檢查 不通過：去掉 - 之後重複的電話（組） 37</div>
<div style="border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;">&nbsp;&nbsp;結果&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;擋下，沒有改到任何東西</div>
</div>
```

v2a 可以照常上線；v2b 先不上。37 組重複要怎麼處理（合併帳號、通知會員擇一、保留較早註冊的那個），是業務判斷，不是工程師在上線當晚能替老闆決定的。先把清單拉給負責的人：

```sql
SELECT REPLACE(phone, '-', '') AS 電話, COUNT(*) AS 帳號數,
       GROUP_CONCAT(CONCAT('#', id, ' ', phone) ORDER BY id SEPARATOR '、') AS 帳號
  FROM members GROUP BY 電話 HAVING COUNT(*) > 1 ORDER BY MIN(id) LIMIT 3;
```

```text
+------------+-----------+-----------------------------------------+
| 電話       | 帳號數    | 帳號                                    |
+------------+-----------+-----------------------------------------+
| 0900007919 |         2 | #1 0900007919、#120001 0900-007-919     |
| 0923764919 |         2 | #3001 0923764919、#120002 0923-764-919  |
| 0947521919 |         2 | #6001 0947521919、#120003 0947-521-919  |
+------------+-----------+-----------------------------------------+
```

這也代表上線的程式不能假設「電話一定不重複」。v2b 還沒上之前，驗證功能要自己處理一支電話對到兩個帳號的情況，例如先擋下並提示聯絡客服。這是 migration 演練帶出來的程式需求，開發機上永遠不會出現。

演練時間要記下來。示範環境 12 萬筆、v2a 的 up 是 0.1 秒；正式機的硬體與負載不同，實際時間會不一樣，但至少知道是秒、分鐘還是小時的量級，才能決定要不要停機、要停多久。

## 剩下 20 分鐘：排程、對外寄送、主流程、回滾

migration 演練完，剩下的項目不需要寫程式，照表逐項打勾就好：

```figure caption="30 分鐘上線檢查表（示範）：時間依風險排序，前一天先把正式備份還原到測試庫" width="720"
<div style="font-family:var(--sans);color:#1B2B3A;font-size:14px;line-height:1.55;text-align:left">
<div style="background:#EEF3F2;border-radius:8px;padding:10px 14px;margin-bottom:10px"><b>前一天</b>　把最近一次正式備份還原到測試庫；對外寄送的設定改成測試用（假收件人、金流測試模式）</div>
<div style="display:grid;grid-template-columns:74px 1fr;gap:8px">
<div style="background:#B03A2E;color:#fff;border-radius:6px;display:flex;align-items:center;justify-content:center;font-weight:700;text-align:center">0–10<br>分</div>
<div style="border:1.5px solid #B03A2E;border-radius:6px;padding:8px 12px"><b>回不去的改動</b>：在正式資料的副本演練 migration 的 up 與 down<br><span style="color:#5A6B75">事前檢查是 0 嗎？up 花幾秒？down 之後結構與資料回到原狀了嗎？</span></div>
<div style="background:#C9861F;color:#fff;border-radius:6px;display:flex;align-items:center;justify-content:center;font-weight:700;text-align:center">10–15<br>分</div>
<div style="border:1.5px solid #C9861F;border-radius:6px;padding:8px 12px"><b>上線後 24 小時內會跑的排程</b>，與會對外寄送、扣款的功能<br><span style="color:#5A6B75">讀寫到這次改過的欄位嗎？第一次執行是幾點？誰會收到？</span></div>
<div style="background:#2F7F78;color:#fff;border-radius:6px;display:flex;align-items:center;justify-content:center;font-weight:700;text-align:center">15–25<br>分</div>
<div style="border:1.5px solid #2F7F78;border-radius:6px;padding:8px 12px"><b>主流程各走一次</b>：登入、下單、付款（測試模式）、後台查詢；最後才是新功能<br><span style="color:#5A6B75">每一項只走最常見的那條路，記下結果</span></div>
<div style="background:#5A6B75;color:#fff;border-radius:6px;display:flex;align-items:center;justify-content:center;font-weight:700;text-align:center">25–30<br>分</div>
<div style="border:1.5px solid #5A6B75;border-radius:6px;padding:8px 12px"><b>寫下回滾</b>：什麼情況要回滾、誰決定、步驟依序是什麼、各要多久<br><span style="color:#5A6B75">down 用的是剛剛演練過的那一份；從備份還原是最後手段</span></div>
</div>
</div>
```

幾個容易漏掉的地方：

- **正式資料的副本會寄出真的簡訊。** 副本裡是真實的電話與 Email，在上面跑排程或測寄送前，一定要先把寄送設定換掉。副本也是個資，用完就刪，不要留在測試機上。
- **排程看「上線後第一次」幾點跑。** 這次的生日簡訊批次凌晨兩點才跑，上線當下一切正常，出事時所有人都睡了。crontab 的時間怎麼確認，可以參考[〈排程設成「每月第一個星期一」，結果連三天都寄出月結表〉](https://hn83320589.github.io/wenda-studio/blog/crontab-three-traps/)。
- **主流程每項只走一條路。** 30 分鐘不夠做完整測試，目標是確認「最多人會走的路沒有斷」。要改的是舊系統、又怕改壞原本的行為，那是另一件事，需要事先補測試，見[〈改舊系統前，先替「現在的行為」補測試〉](https://hn83320589.github.io/wenda-studio/blog/characterization-tests/)。
- **回滾要先寫觸發條件。** 例如「上線後 30 分鐘內，下單失敗超過 3 次就回滾」。沒有事先講好，出事時大家會先花半小時討論要不要回滾。

## 學到什麼

- **時間不夠時，先測回不去的事。** 新功能出錯換回舊版就好；改壞的資料、寄出去的簡訊收不回來。
- **開發機的資料太乾淨。** 這次 migration 在 50 筆測試資料上 up、down 都通過，因為沒有任何一筆會被改到。演練要用正式資料的副本。
- **MySQL／MariaDB 的 DDL 一句一句生效。** 包在交易裡也退不回去，所以 down 要對應 up 做的每一件事；會改寫資料的，原值要先存起來。
- **把會失敗的和回不去的拆開。** 加唯一索引這種可能被資料擋下的，前面放一道事前檢查，不通過就什麼都不改。
- **演練的結果是決策的依據。** 37 組重複帳號怎麼處理、要不要停機、多久內要回滾，都是看了演練結果才能決定的事。

如果你的團隊也是「沒有 QA、上線靠大家多看一眼」，問達工作室可以幫你把下一次上線的改動排出風險順序，寫好可以在正式資料副本上演練的檢查，和一份出事時照著做的回滾步驟。

> 本文的示範資料（開發機 50 筆、正式資料副本 120,037 筆，其中 4,037 筆電話含「-」、37 組去掉「-」後重複）、v1 與 v2 的 migration、交易測試、`preflight.sh`、重複電話清單查詢，以及「down 不覆蓋會員自己改過的電話」的測試，都在 Ubuntu 24.04 沙盒（MariaDB 10.11.14，client 字元集 utf8mb4）上實際執行過，文中的輸出與實際輸出相同；兩張終端機結果圖是把實際輸出重排成圖片，文字未更動，執行秒數重跑時會略有不同。示範資料是用 SQL 依規則產生的虛構資料。DDL 隱含提交只在 MariaDB 實際執行過，MySQL 的部分依官方文件；PostgreSQL 與 SQL Server 的交易式 DDL 沒有在本文環境執行；30 分鐘檢查表的時間分配是示範建議，不是量測結果；生日簡訊批次、回滾觸發條件是情境設定，沒有實作。
