---
title: 上傳商品圖一直失敗，刪掉最大的 log 檔後磁碟還是 100%：磁碟滿了的三個坑，和一支每小時檢查的小腳本
date: 2026-12-16
category: 維護與預防
summary: 磁碟滿了，刪掉最大的 log 檔，df 卻還是 100%；設了 logrotate，隔天 app.log 是 0 bytes，空間卻繼續少；某天 df 只用了一半，還是出現 No space left on device。這篇用一個示範情境把三種情況實際重現：已刪除但還開著的檔案、輪替後程式還在寫舊檔、inode 用完，並附一支同時檢查三件事的 bash 小腳本。
---

週三早上，負責上架的同事說後台上傳商品圖一直失敗，畫面只寫「上傳失敗」。登入主機一看，網站的錯誤紀錄裡是這一行：

```text
No space left on device
```

磁碟滿了。往下查，原因不難找：網站上線時 log 等級留在 `DEBUG`，也沒有設定輪替，一個 `app.log` 默默長了好幾週。有人把它刪掉，以為結案了，結果 `df` 一看，還是 100%。

這篇整理磁碟「滿了」時最常卡住人的三個坑：

1. **刪掉檔案，空間沒有回來**
2. **設了輪替，程式還在寫舊檔**
3. **空間還有一半，卻一樣說磁碟滿了**

最後附一支每小時跑一次的小腳本，把這三件事一起檢查。

以下的系統、路徑、檔名、時間都是虛構的示範情境。文中的指令與輸出都是在 Ubuntu 24.04 沙盒裡實際執行的結果；為了能重現，磁碟縮成 20 MB、inode 上限 2,000 個，正式主機的數字會大得多。

## 示範環境：一支一直開著 log 檔的「網站」

網站本身用一支 bash 小程式模擬。它的行為和很多服務一樣：啟動時開啟 log 檔一次，之後一直用同一個檔案代號（file descriptor）往後寫；收到 `HUP` 訊號時重新開檔。

```bash
#!/bin/bash
# shop-web：模擬網站程式，啟動時開啟 log 檔，之後每 5 秒寫入約 1 MB 的 DEBUG 紀錄
LOG=$1; CHUNK=$2
exec 3>>"$LOG"                  # 開檔一次，之後一直用同一個檔案代號（fd 3）寫入
trap 'exec 3>>"$LOG"' HUP       # 收到 HUP 訊號時重新開啟 log 檔
while :; do
  cat "$CHUNK" >&3 3>&- 2>/dev/null
  sleep 5 3>&-
done
```

`/srv/shop` 是網站的資料磁碟，底下有 `log`、`uploads`（商品圖）、`sessions`（登入狀態）三個目錄。

## 先找出是誰把磁碟吃掉

磁碟滿了，第一步是 `df` 看使用率，第二步是 `du` 找出最大的目錄：

```text
$ df -h /srv/shop
Filesystem      Size  Used Avail Use% Mounted on
tmpfs            20M   20M     0 100% /srv/shop
$ cp p1001.jpg /srv/shop/uploads/
cp: error writing '/srv/shop/uploads/p1001.jpg': No space left on device
$ du -xh --max-depth=1 /srv/shop | sort -h
0	/srv/shop/sessions
2.7M	/srv/shop/uploads
18M	/srv/shop/log
20M	/srv/shop
$ ls -lh /srv/shop/log/
total 18M
-rw-r--r-- 1 root root 18M Dec 16 09:04 app.log
```

`du` 的 `-x` 是只算同一個檔案系統，不會跑去算掛在底下的其他磁碟；`sort -h` 讓 `2.7M`、`18M` 這種帶單位的數字能正確排序。

一眼就看出來：`app.log` 占了九成。

## 坑一：刪掉檔案，空間沒有回來

直覺的做法是直接刪掉：

```text
$ rm /srv/shop/log/app.log
$ df -h /srv/shop
Filesystem      Size  Used Avail Use% Mounted on
tmpfs            20M   20M     0 100% /srv/shop
$ du -sh /srv/shop
2.7M	/srv/shop
```

檔案刪了，`df` 還是 100%。而且 `df` 說用了 20M，`du` 把所有看得到的檔案加起來只有 2.7M。**`df` 和 `du` 對不起來，就是這個坑的訊號。**

原因是：在 Linux 上，`rm` 只是把檔名從目錄裡拿掉。只要還有程式開著這個檔案，資料就會留在磁碟上，直到最後一個開著它的程式把它關掉為止。網站程式啟動時就開了 `app.log`，一直沒關，所以空間一點都沒放出來。

`du` 是照目錄裡的檔名一個一個加，看不到這種已經沒有檔名的檔案；`df` 問的是整個檔案系統用了多少，所以看得到。

```figure caption="實際執行結果：rm 之後，df 和 du 差了將近 17 MB，差額就是被網站程式開著、已經沒有檔名的 app.log" width="720"
<div style="font-family:var(--sans);font-size:16px;text-align:left">
<div style="color:#5A6B75;margin-bottom:10px">/srv/shop（20 MB）在 <span style="font-family:var(--mono)">rm app.log</span> 之後</div>
<div style="display:flex;height:46px;border-radius:6px;overflow:hidden;border:2px solid #1B2B3A">
<div style="width:13.5%;background:#2F7F78;color:#fff;display:flex;align-items:center;justify-content:center;font-size:14px">2.7M</div>
<div style="width:86.5%;background:repeating-linear-gradient(45deg,#F6D5CF,#F6D5CF 8px,#FBEDE9 8px,#FBEDE9 16px);color:#B03A2E;display:flex;align-items:center;justify-content:center;font-weight:700">已刪除、但還被開著的 app.log：18,206,720 bytes</div>
</div>
<div style="display:grid;grid-template-columns:150px 1fr;gap:8px 12px;margin-top:14px;align-items:center">
<div style="font-family:var(--mono);background:#DCEAE7;border:2px solid #2F7F78;border-radius:6px;padding:6px 10px">du -sh</div><div>照檔名加總：只看得到 <b style="color:#2F7F78">uploads 的 2.7M</b></div>
<div style="font-family:var(--mono);background:#F2F4F5;border:2px solid #1B2B3A;border-radius:6px;padding:6px 10px">df -h</div><div>問檔案系統：<b>20M 全部用掉</b>，包含沒有檔名的那一塊</div>
<div style="font-family:var(--mono);background:#FBEDE9;border:2px solid #B03A2E;border-radius:6px;padding:6px 10px">lsof +L1</div><div>找出那一塊：<b style="color:#B03A2E">shop-web（PID 1493）的 fd 3</b></div>
</div>
</div>
```

### 找出是哪個程式開著

`lsof +L1` 列出「連結數小於 1」，也就是已經沒有檔名、但還被開著的檔案；`-a` 讓它只列 `/srv/shop` 上的：

```text
$ lsof -a +L1 /srv/shop
COMMAND   PID USER   FD   TYPE DEVICE SIZE/OFF NLINK NODE NAME
shop-web 1493 root    3w   REG   0,43 18206720     0   14 /srv/shop/log/app.log (deleted)
```

主機上沒有 `lsof` 時，直接看 `/proc` 也查得到：

```text
$ find /proc/[0-9]*/fd -lname '/srv/shop/*(deleted)' -printf '%p -> %l\n' 2>/dev/null
/proc/1493/fd/3 -> /srv/shop/log/app.log (deleted)
```

`/proc/1493/fd/3` 的意思是：PID 1493 這個程式的第 3 號檔案代號，指向一個已經被刪除的 `app.log`。不管用哪個方法，都要用 root 執行，才看得到其他使用者的程式開著哪些檔案。

### 怎麼把空間拿回來

有兩個做法，通常兩個都要做：

**先止血：透過 `/proc` 把那個檔案截斷成 0。** 不用重啟程式，空間馬上回來：

```text
$ : > /proc/1493/fd/3
$ df -h /srv/shop
Filesystem      Size  Used Avail Use% Mounted on
tmpfs            20M  2.7M   18M  14% /srv/shop
```

但程式還是繼續往那個「沒有檔名」的檔案寫。過 11 秒再看，它又長回 2 MB 了，而且這些 log 你沒有任何方法用檔名打開來看：

```text
$ lsof -a +L1 /srv/shop
COMMAND   PID USER   FD   TYPE DEVICE SIZE/OFF NLINK NODE NAME
shop-web 1493 root    3w   REG   0,43  2000168     0   14 /srv/shop/log/app.log (deleted)
```

**再根治：讓程式重新開檔。** 送 `HUP` 讓它重新開啟 `app.log`（這是模擬程式支援的方式；實際的服務要看它支援什麼，常見的是 `systemctl reload` 或重啟服務）。舊的檔案被關掉，空間才真的釋放，新的 `app.log` 也回到目錄裡：

```text
$ kill -HUP 1493
（過了 6 秒）
$ lsof -a +L1 /srv/shop
$ ls -lh /srv/shop/log/
total 980K
-rw-r--r-- 1 root root 977K Dec 16 09:04 app.log
$ df -h /srv/shop
Filesystem      Size  Used Avail Use% Mounted on
tmpfs            20M  3.6M   17M  18% /srv/shop
```

`lsof` 沒有輸出，表示已經沒有「刪了還開著」的檔案。

下次要清掉一個正在被寫的 log，**一開始就用截斷，不要用 `rm`**：`: > /srv/shop/log/app.log` 或 `truncate -s 0 /srv/shop/log/app.log`。檔名留著、內容清空，程式繼續寫同一個檔案，不會有看不見的空間被占住。要保留內容的話，先複製或壓縮到別的磁碟再截斷。

## 坑二：設了輪替，程式還在寫舊檔

清完之後，下一步是設定 logrotate，讓 log 每天換一個檔、舊的壓縮、只留 14 份。很常見的第一版長這樣：

```text
$ cat /etc/logrotate.d/shop
/srv/shop/log/app.log {
    daily
    rotate 14
    compress
    missingok
    notifempty
    create 0644 root root
}
```

手動強制輪替一次，看起來很正常：

```text
$ logrotate -f /etc/logrotate.d/shop
$ ls -l /srv/shop/log/
total 124
-rw-r--r-- 1 root root      0 Dec 16 09:05 app.log
-rw-r--r-- 1 root root 124977 Dec 16 09:05 app.log.1.gz
```

但過 11 秒再看，`app.log` 還是 0，網站明明一直在寫 log：

```text
$ ls -l /srv/shop/log/
total 124
-rw-r--r-- 1 root root      0 Dec 16 09:05 app.log
-rw-r--r-- 1 root root 124977 Dec 16 09:05 app.log.1.gz
$ lsof -a +L1 /srv/shop
COMMAND   PID USER   FD   TYPE DEVICE SIZE/OFF NLINK NODE NAME
shop-web 1620 root    3w   REG   0,43  4000336     0    5 /srv/shop/log/app.log.1 (deleted)
```

logrotate 做的事是：把 `app.log` 改名成 `app.log.1`、建一個新的空白 `app.log`、再把 `app.log.1` 壓縮成 `.gz` 並刪掉原檔。可是網站手上拿的還是原本那個檔案，改名不影響它，它就繼續往 `app.log.1` 寫；接著 `app.log.1` 被壓縮後刪掉，又變回坑一：**一個看不到檔名、還在長大的檔案。** 每天輪替一次，就多留一個。

修正的方式有兩種，看程式支不支援「重新開檔」。

**程式支援重新開檔：輪替後通知它，並延後一天壓縮。**

```text
$ cat /etc/logrotate.d/shop
/srv/shop/log/app.log {
    daily
    rotate 14
    compress
    delaycompress
    missingok
    notifempty
    create 0644 root root
    postrotate
        pkill -HUP -x shop-web || true
    endscript
}
```

- `postrotate`：輪替完送 `HUP`，讓網站開新的 `app.log`。實際的服務改成它支援的指令，例如 `systemctl reload 服務名稱`。
- `delaycompress`：這次輪替出來的 `app.log.1` 先不壓縮，下次輪替才壓。萬一程式收到通知前又寫了幾行，那幾行還在一個有檔名的檔案裡，不會被壓縮後刪掉。

連續輪替兩次，結果是預期的樣子：`app.log` 持續在長，`app.log.1` 停住，更舊的壓縮成 `.gz`，也沒有「刪了還開著」的檔案：

```text
$ ls -l /srv/shop/log/
total 4036
-rw-r--r-- 1 root root 2000168 Dec 16 09:06 app.log
-rw-r--r-- 1 root root 2000168 Dec 16 09:06 app.log.1
-rw-r--r-- 1 root root  124977 Dec 16 09:05 app.log.2.gz
$ lsof -a +L1 /srv/shop
```

**程式不支援重新開檔：用 `copytruncate`。** logrotate 會先複製一份，再把原檔截斷，程式繼續寫同一個檔案。代價有三個：

- 複製和截斷之間寫進來的幾行會遺失（logrotate 的說明文件有寫明，本文沒有實測遺失的情況）。
- 輪替的當下需要多一份 log 的空間，磁碟快滿時才輪替，可能會複製失敗。
- 程式必須用「附加模式」開檔。實測把模擬程式的 `exec 3>>` 改成 `exec 3>`（不是附加模式），`copytruncate` 之後程式會從原本的位置繼續寫，檔案前面變成一段空洞：

```text
$ ls -ls /srv/shop/log
total 2936
 980 -rw-r--r-- 1 root root 3000252 Dec 16 09:06 app.log
1956 -rw-r--r-- 1 root root 2000168 Dec 16 09:06 app.log.1
$ du -h --apparent-size /srv/shop/log/app.log
2.9M	/srv/shop/log/app.log
$ du -h /srv/shop/log/app.log
980K	/srv/shop/log/app.log
```

截斷後只寫了約 1 MB，`ls` 卻顯示將近 3 MB，前面 2 MB 讀出來全是空字元。這種檔案拿去 `grep`、下載、備份都很麻煩。換回附加模式（`exec 3>>`）用同一個設定再測一次，截斷後的 `app.log` 是 1,000,084 bytes，和實際寫入的量一樣，沒有空洞。

```figure caption="實際執行結果整理：同一支網站程式，三種輪替設定的差別" width="640"
<div style="font-family:var(--sans);font-size:17px;text-align:left;display:grid;gap:12px">
<div style="border:2px solid #B03A2E;border-radius:8px;padding:12px 16px;background:#FBEDE9">
<div style="font-weight:700;color:#B03A2E">✗ create＋compress，沒有通知程式</div>
<div style="font-family:var(--mono);font-size:15px;margin:6px 0">app.log 0 bytes／app.log.1.gz 124977 bytes</div>
<div>程式還在寫 <span style="font-family:var(--mono)">app.log.1</span>，壓縮後被刪掉，<b style="color:#B03A2E">變成看不見的檔案繼續長</b></div>
</div>
<div style="border:2px solid #2F7F78;border-radius:8px;padding:12px 16px;background:#DCEAE7">
<div style="font-weight:700;color:#2F7F78">✓ create＋postrotate 通知＋delaycompress</div>
<div style="font-family:var(--mono);font-size:15px;margin:6px 0">app.log 持續長大／app.log.1 停住／app.log.2.gz</div>
<div>程式收到通知、開新檔；<b style="color:#2F7F78">沒有刪了還開著的檔案</b></div>
</div>
<div style="border:2px solid #C9861F;border-radius:8px;padding:12px 16px;background:#FBF1DF">
<div style="font-weight:700;color:#9A6414">△ copytruncate（程式不支援重新開檔時）</div>
<div style="font-family:var(--mono);font-size:15px;margin:6px 0">附加模式：1000084 bytes，正常<br>非附加模式：顯示 3000252 bytes，實占 980K</div>
<div>可以用，但<b style="color:#9A6414">程式要用附加模式開檔</b>，輪替瞬間的幾行可能遺失</div>
</div>
</div>
```

最後別忘了源頭：這個情境的 log 會長這麼快，是因為正式環境留著 `DEBUG` 等級，連每次查詢的參數都記下來。**輪替是讓 log 不會無限長，把等級調回 `INFO` 或 `WARNING` 才是讓它不要長那麼快。**

## 坑三：空間還有一半，卻一樣說磁碟滿了

log 的問題解決一個月後，上傳又失敗了。這次錯誤訊息有一點不一樣：

```text
$ cp p1001.jpg /srv/shop/uploads/
cp: cannot create regular file '/srv/shop/uploads/p1001.jpg': No space left on device
$ df -h /srv/shop
Filesystem      Size  Used Avail Use% Mounted on
tmpfs            20M   12M  8.7M  57% /srv/shop
```

空間只用了 57%，卻說沒有空間。要看的是另一個數字：

```text
$ df -i /srv/shop
Filesystem     Inodes IUsed IFree IUse% Mounted on
tmpfs            2000  2000     0  100% /srv/shop
```

每個檔案（和目錄）都要占用一個 inode，用來記錄它的大小、權限、資料放在哪裡。inode 用完了，就算空間還很多，也建立不了新檔案。ext4 這類檔案系統的 inode 總數是格式化時就決定的，不會因為空間還有剩就自動增加。

注意兩次錯誤訊息的差別：第一次是 `error writing`（檔案建得起來，寫到一半沒空間），這次是 `cannot create`（連檔案都建不起來）。在這兩次示範裡，這個差別剛好對應「空間滿」和「inode 滿」，可以當成一個先看哪個數字的線索。

找出哪個目錄的檔案最多，用 `du --inodes`：

```text
$ du --inodes -x --max-depth=1 /srv/shop | sort -n
2	/srv/shop/log
10	/srv/shop/uploads
1987	/srv/shop/sessions
2000	/srv/shop
$ ls /srv/shop/sessions | head -3
sess_0005fbec3a2dc378f27037e034
sess_002dfd9337701cdbfd701266aa
sess_0040181ffe2eb11ff87d467cf8
```

幾乎全是 session 檔：每個訪客、每次登入都留下一個小檔案，卻沒有任何機制清掉。每個檔案只有幾十 bytes，空間看不出來，inode 卻一個一個被吃光。暫存檔、縮圖快取、排程每次產生的小報表，也常是同樣的情況。

清理之前，先確認 session 的有效期限。示範情境的登入狀態最多保留 24 小時，所以超過 24 小時沒更新的檔案可以刪；如果你的系統有「記住我 30 天」，就不能用這個條件，否則會把使用者登出。

```text
$ find /srv/shop/sessions -type f -mmin +1440 | wc -l
1949
$ find /srv/shop/sessions -type f -mmin +1440 -delete
$ df -i /srv/shop
Filesystem     Inodes IUsed IFree IUse% Mounted on
tmpfs            2000     51  1949    3% /srv/shop
$ cp p1001.jpg /srv/shop/uploads/
```

先 `wc -l` 數一次、確認數量合理，再加上 `-delete`。`-mmin +1440` 是「修改時間超過 1,440 分鐘」，比 `-mtime +1` 直觀：`-mtime +1` 實際上是超過 2 天，很容易誤會。

這只是止血。長期的做法是讓程式（或框架）本身的 session 清理機制正常運作，或改把 session 存在資料庫、Redis 這類有到期設定的地方；真的只能靠排程清理，就把上面這行放進每天的排程，並把有效期限寫在旁邊的註解裡。

## 預防：一支每小時檢查三件事的腳本

三個坑有一個共同點：**都是在使用者回報「功能壞了」之後才被發現。** 其實它們都有前兆，只是平常沒有人看。下面這支腳本把三件事一起檢查：空間使用率、inode 使用率，以及「已刪除但還被開著」的檔案有多大。

```bash
#!/bin/bash
# disk-check.sh：檢查磁碟空間、inode，以及「已刪除但仍被程式開著」的檔案
# 用法：disk-check.sh /srv/shop [/ ...]
# 任何一項超過門檻，結束代碼為 1，交給排程決定要不要通知
set -u
WARN_PCT=${WARN_PCT:-80}          # 空間或 inode 使用率超過幾 % 就警告
DELETED_MB=${DELETED_MB:-100}     # 已刪除仍開著的檔案合計超過幾 MB 就警告
status=0

for mnt in "$@"; do
  read -r space inode < <(df --output=pcent,ipcent "$mnt" | tail -1 | tr -d '%')
  dev=$(stat -c %d "$mnt")

  # 已刪除、但還有程式開著的檔案：只算在這個掛載點上的，同一個檔案被開多次只算一次
  declare -A files=() procs=()
  deleted_kb=0
  while read -r fd; do
    info=$(stat -L -c '%d %i %s' "$fd" 2>/dev/null) || continue
    read -r fdev ino size <<< "$info"
    [[ $fdev == "$dev" ]] || continue
    pid=${fd#/proc/}; pid=${pid%%/*}
    procs[$pid]="$(cat "/proc/$pid/comm" 2>/dev/null)($pid)"
    [[ -n ${files[$ino]:-} ]] && continue
    files[$ino]=1
    deleted_kb=$(( deleted_kb + size / 1024 ))
  done < <(find /proc/[0-9]*/fd -lname '*(deleted)' 2>/dev/null)

  deleted_mb=$(( deleted_kb / 1024 ))
  msg="$mnt 空間 ${space}%，inode ${inode}%，已刪除仍開著 ${deleted_mb} MB"
  (( ${#procs[@]} )) && msg+="（${procs[*]}）"
  if (( space >= WARN_PCT || inode >= WARN_PCT || deleted_mb >= DELETED_MB )); then
    echo "警告：$msg"
    status=1
  else
    echo "正常：$msg"
  fi
  unset files procs
done
exit $status
```

幾個設計上的考量：

- **用裝置編號判斷檔案在哪個磁碟上**，而不是比對路徑開頭。這樣檢查 `/` 時，不會把掛在 `/srv/shop` 的磁碟上的檔案也算進來。
- **同一個檔案只算一次。** 一個 log 檔可能被主程式和它的子程式同時開著，用 inode 編號去重複，大小才不會重複計算。
- **結束代碼代表結果。** 腳本本身不寄信，讓排程用結束代碼決定要不要通知，之後換通知方式不用改腳本。
- **要用 root 執行**，才看得到所有程式開著的檔案。

在坑一的狀態下（`rm` 之後、程式還開著）執行。示範的磁碟很小，所以把門檻調成 5 MB：

```text
$ DELETED_MB=5 disk-check.sh /srv/shop; echo "結束代碼 $?"
警告：/srv/shop 空間 100%，inode 1%，已刪除仍開著 17 MB（shop-web(1871)）
結束代碼 1
$ kill -HUP $(pgrep -x shop-web)
（過了 6 秒）
$ DELETED_MB=5 disk-check.sh /srv/shop; echo "結束代碼 $?"
正常：/srv/shop 空間 18%，inode 1%，已刪除仍開著 0 MB
結束代碼 0
```

在坑三的狀態下（inode 用完），空間只有 57%，一樣會警告：

```text
$ disk-check.sh /srv/shop; echo "結束代碼 $?"
警告：/srv/shop 空間 57%，inode 100%，已刪除仍開著 0 MB
結束代碼 1
```

（清掉過期 session 之後再執行一次是「正常：/srv/shop 空間 21%，inode 3%，已刪除仍開著 0 MB」，結束代碼 0。小檔案每個至少也占一個區塊，所以清掉之後空間也跟著降。）

放進排程，每小時跑一次，不通過就寄信。下面這段排程設定**沒有在沙盒實際執行**，`mail` 指令與收件地址請換成你主機上能用的通知方式：

```text
# /etc/cron.d/disk-check（未實際執行，僅示意）
0 * * * * root /usr/local/bin/disk-check.sh /srv/shop / > /tmp/disk-check.txt 2>&1 || mail -s "磁碟檢查未通過" admin@example.com < /tmp/disk-check.txt
```

門檻建議從 80% 開始。等到 95% 才通知，往往來不及在下班前處理；log 一天長多少、上傳一天多多少，觀察一兩週之後再調整。

## 整個排查流程

```mermaid caption="出現 No space left on device 時的排查順序"
flowchart TB
    S["錯誤：No space left on device"] --> D{"df -h<br/>使用率接近 100%？"}
    D -- 是 --> U["du -xh 找出最大的目錄"]
    U --> M{"du 加總和 df<br/>差很多？"}
    M -- 否 --> C["清掉或搬走大檔<br/>正在寫的 log 用截斷，不用 rm"]
    M -- 是 --> L["lsof +L1 找出<br/>已刪除但還開著的檔案"]
    L --> R["截斷止血<br/>再讓程式重新開檔"]
    D -- 否 --> I{"df -i<br/>inode 接近 100%？"}
    I -- 是 --> N["du --inodes 找出小檔最多的目錄<br/>確認保留期限後清理"]
    I -- 否 --> O["確認錯誤裡的路徑<br/>是不是寫到別的磁碟"]
    C --> P["補上預防：輪替設定、清理排程<br/>disk-check 每小時檢查"]
    R --> P
    N --> P
    style L fill:#F6D5CF,stroke:#B03A2E
    style N fill:#F6D5CF,stroke:#B03A2E
    style P fill:#DCEAE7,stroke:#2F7F78
```

## 結論

磁碟滿了不難修，難的是「以為修好了」：

- **`df` 和 `du` 對不起來，就去找已刪除但還開著的檔案。** `lsof -a +L1 /掛載點`，或在 `/proc/*/fd` 裡找 `(deleted)`。
- **正在寫的 log 用截斷，不要用 `rm`。** 已經刪了，就截斷止血，再讓程式重新開檔。
- **logrotate 要讓程式知道換檔了。** 支援重新開檔就用 `postrotate` 通知加上 `delaycompress`；不支援才用 `copytruncate`，並確認程式是附加模式開檔。
- **`df -h` 不滿，也要看 `df -i`。** 錯誤是「建不出檔案」時，先懷疑 inode。
- **把三件事放進每小時的檢查。** 空間、inode、已刪除仍開著的檔案，一支小腳本就能在使用者發現之前先通知你。

如果你的主機也出現過「清完又滿」、「明明還有空間卻說滿了」，問達工作室可以先把空間被誰占走、為什麼一直長找出來，再把輪替與檢查補上。

> 本文的指令、`shop-web` 模擬程式與 `disk-check.sh` 都在 Ubuntu 24.04（bash 5.2.21、GNU coreutils 9.4、logrotate 3.21.0、lsof 4.95.0）實際執行過，文中的輸出與實際輸出相同；示範磁碟是 20 MB、inode 上限 2,000 的 tmpfs，log 內容與 session 檔是用小程式產生的測試資料。`/etc/cron.d/disk-check` 的排程設定與 `mail` 通知沒有實際執行。`copytruncate` 在複製與截斷之間可能遺失資料，是依 logrotate 說明文件，本文沒有實測；ext4 的 inode 數量在格式化時決定，也是依官方說明，示範用的是 tmpfs。
