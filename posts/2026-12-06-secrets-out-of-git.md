---
title: 密碼刪掉了、也加進 .gitignore，git 歷史裡還是查得到：密碼與金鑰搬出程式的最小做法
date: 2026-12-06
category: 部署與環境
summary: 把密碼從設定檔刪掉、再把檔案加進 .gitignore，常常以為就處理完了。這篇用一個 .NET 示範專案說明這樣做的兩個漏洞，以及最小的修法：先換密碼，設定檔只放非機密的值，本機用 user-secrets、正式機用權限 600 的環境變數檔，程式啟動時檢查設定來源，commit 前再擋一次。文中程式與指令都在沙盒實際執行過。
---

11 月 20 日，有人發現訂單通知程式的 `appsettings.json` 裡寫著資料庫和寄信的密碼，而且整個檔案都在 git 裡。負責的工程師當天就處理了：把兩個密碼刪掉，把 `appsettings.json` 加進 `.gitignore`，commit 訊息寫「移除密碼，appsettings.json 不進版控」。

兩週後要把 repo 開給新的外包，交接前再檢查一次，發現兩件事：

1. 工程師為了在自己電腦上跑，又把密碼填回 `appsettings.json`。`git status` 顯示這個檔案「已修改」，下一次 `git commit -a` 就會把密碼再送進去一次。
2. 舊的兩個 commit 裡，密碼還在。任何拿到 repo 的人，一個指令就查得到。

「移除密碼」那個 commit 沒有做錯什麼，只是它只處理了「現在這一版」，沒有處理「以前每一版」和「以後每一版」。

以下的專案名稱、主機、帳號、密碼與時間都是虛構的示範情境。文中的 C# 程式、git 指令與檢查腳本，都在 Ubuntu 24.04、.NET SDK 8.0.134、git 2.43.0 實際執行過，輸出與文中相同；沒有執行的部分會另外標明。

## 為什麼 .gitignore 沒有擋住

`.gitignore` 只對「還沒被追蹤」的檔案有效。`appsettings.json` 從第一個 commit 就在 git 裡，之後再寫進 `.gitignore`，git 仍然會繼續追蹤它的每一次修改。

用 `git check-ignore` 就看得出來：一般模式不回應任何東西，因為已追蹤的檔案根本不套用忽略規則；加上 `--no-index` 才會告訴你「規則是有對到的」。再用 `git grep` 搜尋每一個 commit，舊密碼就出現了：

```figure caption="實際執行結果：檔案明明寫在 .gitignore 裡，git 仍然追蹤它；前兩個 commit 的密碼也還在歷史裡" width="820"
<div style="font-family:var(--mono);font-size:12px;line-height:1.8;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;white-space:pre"><span style="color:#6CC0B5">$ git status --short</span>
 M appsettings.json
<span style="color:#6CC0B5">$ git check-ignore -v appsettings.json</span>
<span style="color:#8FA3AD;font-family:var(--sans)">（沒有輸出，結束代碼 1）</span>
<span style="color:#6CC0B5">$ git check-ignore -v --no-index appsettings.json</span>
.gitignore:1:appsettings.json	appsettings.json
<span style="color:#6CC0B5">$ git ls-files appsettings.json</span>
appsettings.json
<span style="display:block;height:10px"></span><span style="color:#6CC0B5">$ git grep -n -I -i 'password' $(git rev-list --all)</span>
eade999:appsettings.json:3:    "Main": "Server=db01;Database=shop;User Id=notify;Password=;"
eade999:appsettings.json:9:    "Password": ""
<span style="display:block;background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">c7f1a02:appsettings.json:3:    "Main": "Server=db01;Database=shop;User Id=notify;Password=Shop#2026db;"
c7f1a02:appsettings.json:9:    "Password": "Mail@pass88"
24a1f7c:appsettings.json:3:    "Main": "Server=db01;Database=shop;User Id=notify;Password=Shop#2026db;"
24a1f7c:appsettings.json:9:    "Password": "Mail@pass88"</span></div>
```

（`git grep` 的輸出原本是完整的 40 碼雜湊值，圖中截成 7 碼方便閱讀。）

最新的 `eade999` 確實是空的，但 `c7f1a02` 和 `24a1f7c` 都還留著。也可以用 `git log --all --oneline -S 'Mail@pass88'` 找出這個字串是在哪個 commit 加入、哪個 commit 移除的，這個示範專案會列出 `24a1f7c`（加入）和 `eade999`（移除）兩筆。

## 第一件事：換密碼，不是改寫歷史

看到歷史裡有密碼，很多人的第一反應是「把歷史洗掉」。但更重要的問題是：**在這段時間裡，誰拿過這個 repo？** 每一個 clone 過的人、每一台 CI 主機、每一份備份或 zip，都有完整的歷史。洗掉自己這一份，洗不掉別人手上的。

所以順序是：

1. **先換密碼。** 資料庫帳號、寄信帳號，在各自的後台改成新密碼。舊密碼一換，歷史裡那一份就沒有用了。
2. **把新密碼放到 git 以外的地方**（下一節），正式機改好、確認程式能跑。
3. **最後才考慮要不要改寫歷史**（後面會談）。

第 1 步要先跟正式機的設定一起安排：資料庫密碼一換，正式機上還用舊密碼的程式就會連不上。常見的做法是挑一個離峰時間，換密碼、改正式機設定、重啟服務一起做完。

## 設定分三個地方放

這次的根本問題是，「主機名稱、每批幾筆」這類一般設定，和「資料庫密碼」放在同一個檔案裡。前者應該進版控，後者不應該。所以拆開：

```mermaid caption="一般設定進版控；機密設定在開發者電腦用 user-secrets、在正式機用環境變數；程式啟動時檢查來源，不對就不啟動"
flowchart LR
    subgraph REPO["git（所有人都拿得到）"]
        direction TB
        A["appsettings.json<br/>主機、帳號、每批筆數<br/>不放密碼"]
        H[".gitignore 排除 .env<br/>pre-commit 檢查"]
    end
    subgraph DEV["開發者電腦"]
        U["user-secrets<br/>使用者目錄下的 secrets.json<br/>只在 Development 載入"]
    end
    subgraph PROD["正式機"]
        direction TB
        E["order-notify.env<br/>權限 600"] --> V["環境變數<br/>ConnectionStrings__Main<br/>Smtp__Password"]
    end
    A --> C{"啟動檢查"}
    U --> C
    V --> C
    C -->|"缺少，或密碼來自 appsettings"| X["印出原因，不啟動"]
    C -->|通過| R["開始寄信"]
    style X fill:#F6D5CF,stroke:#B03A2E
```

改完之後，`appsettings.json` 只剩下這些：

```json
{
  "Smtp": {
    "Host": "smtp.example.com",
    "Port": 587,
    "User": "notify@example.com"
  },
  "Notify": { "BatchSize": 100 }
}
```

`appsettings.json` 從 `.gitignore` 拿掉，回到版控；`.gitignore` 改成排除真正放機密的檔案：

```text
# 本機與正式機的機密設定，不進版控
.env
*.env
appsettings.*.local.json
bin/
obj/
```

**開發者電腦：user-secrets。** .NET 內建的 user-secrets 把值存在專案資料夾以外，Linux 上是使用者目錄的 `.microsoft/usersecrets/` 底下、以專案 `UserSecretsId` 命名的資料夾裡的 `secrets.json`。專案檔加上 `<UserSecretsId>` 後，在專案資料夾執行：

```text
$ dotnet user-secrets set "ConnectionStrings:Main" "Server=localhost;Database=shop_dev;User Id=dev;Password=LocalOnly#1;"
Successfully saved ConnectionStrings:Main = Server=localhost;Database=shop_dev;User Id=dev;Password=LocalOnly#1; to the secret store.
$ dotnet user-secrets set "Smtp:Password" "dev-smtp-pass"
Successfully saved Smtp:Password = dev-smtp-pass to the secret store.
$ ls -l ~/.microsoft/usersecrets/order-notify-demo/
-rw------- 1 root root  141 Dec  6 09:05 secrets.json
```

（`ls` 的輸出只留檔案那一行。）有三點要知道：

- 它**沒有加密**，就是一個純文字 JSON 檔，只是放在 repo 外面，不會被 commit。
- `dotnet user-secrets set` 執行成功時，會把你設的值原樣印在畫面上（上面的輸出就是），指令本身也可能留在 shell 的歷史紀錄裡。在共用畫面或錄影時要注意。
- 用 `Host.CreateApplicationBuilder` 或 ASP.NET Core 預設的建立方式時，**只有環境是 Development 才會載入** user-secrets。後面正式機的測試裡，這台電腦上明明有 user-secrets，切成 Production 就讀不到，這是預期的行為。

Windows 上 user-secrets 存放的位置不同，本文環境沒有 Windows，沒有實際確認。

**正式機：環境變數檔。** 正式機用環境變數提供密碼。名稱裡的 `:` 換成雙底線 `__`，`Smtp:Password` 就是 `Smtp__Password`（這個對應方式在〈[AI 寫的程式本機能跑、上線就壞](https://hn83320589.github.io/wenda-studio/blog/ai-code-local-vs-server/)〉談過）。值寫在主機上的一個檔案，權限設成只有 root 讀得到：

```text
$ cat /etc/order-notify/order-notify.env
DOTNET_ENVIRONMENT=Production
ConnectionStrings__Main=Server=db01;Database=shop;User Id=notify;Password=NewPass#1206;
Smtp__Password=NewMail#1206
$ ls -l /etc/order-notify/order-notify.env
-rw------- 1 root root 146 Dec  6 09:05 /etc/order-notify/order-notify.env
```

（示範環境裡這個檔案放在另一個資料夾，路徑改寫成正式機的樣子，內容與權限相同。）用 systemd 執行時，在 service 檔指定這個檔案：

```ini
# /etc/systemd/system/order-notify.service（節錄；本文環境沒有 systemd，這段沒有實際執行）
[Service]
User=ordernotify
WorkingDirectory=/srv/order-notify
EnvironmentFile=/etc/order-notify/order-notify.env
ExecStart=/usr/bin/dotnet /srv/order-notify/OrderNotify.dll
```

`EnvironmentFile` 是由 systemd 讀取再交給程式，所以檔案可以只讓 root 讀，執行程式的 `ordernotify` 帳號不需要讀檔權限。這點同樣沒有在本文環境驗證，設定前請在自己的主機確認。

注意這個檔案**不能直接拿 shell 的 `source` 載入**：連線字串裡的分號在 shell 裡是指令分隔符號。實測用 bash 載入，`ConnectionStrings__Main` 只剩 `Server=db01`，後面的 `User Id=notify` 還被當成指令執行，出現 `User: command not found`。示範時我另外寫了一支逐行讀取、不經過 shell 展開的小腳本來模擬 `EnvironmentFile`，並先用 `printenv` 確認兩個值都完整。

Laravel 專案的原則相同：`.env` 不進版控，`.env.example` 只列出要哪些鍵、不放值。

## 程式啟動時檢查：缺什麼、從哪裡來

設定拆成三個地方之後，最常出的問題是「正式機少設了一個」，程式要等到第一次寄信才失敗。所以讓程式一啟動就檢查，而且順便檢查**密碼是從哪裡讀到的**：

```csharp
// 啟動時檢查設定：缺什麼、從哪裡來；密碼只顯示來源，不顯示內容
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.Configuration.EnvironmentVariables;
using Microsoft.Extensions.Hosting;

var builder = Host.CreateApplicationBuilder(args);
var config = (IConfigurationRoot)builder.Configuration;

string[] required = { "Smtp:Host", "Smtp:User", "Notify:BatchSize" };   // 一般設定
string[] secrets  = { "ConnectionStrings:Main", "Smtp:Password" };      // 機密設定

Console.WriteLine($"環境：{builder.Environment.EnvironmentName}");
var problems = new List<string>();

foreach (var key in required.Concat(secrets))
{
    bool isSecret = secrets.Contains(key);
    var source = FindSource(config, key);
    string shown = source is null ? "（缺少）" : isSecret ? "（已設定，不顯示）" : config[key]!;
    Console.WriteLine($"  {key,-24} {shown,-20} 來源：{source ?? "-"}");

    if (source is null)
        problems.Add($"缺少 {key}");
    else if (isSecret && source.StartsWith("appsettings"))
        problems.Add($"{key} 放在 {source}，這個檔案會進版控");
}

if (problems.Count > 0)
{
    Console.WriteLine("設定檢查未通過，程式不啟動：");
    problems.ForEach(p => Console.WriteLine($"  - {p}"));
    return 1;
}
Console.WriteLine("設定檢查通過");
// 這裡才開始真正的工作：await builder.Build().RunAsync();
return 0;

// 後加入的來源會蓋掉前面的，所以從最後一個往前找；空字串視為沒有設定
static string? FindSource(IConfigurationRoot root, string key)
{
    foreach (var p in root.Providers.Reverse())
    {
        if (p.TryGet(key, out var v) && !string.IsNullOrWhiteSpace(v))
            return p switch
            {
                FileConfigurationProvider f => f.Source.Path ?? "檔案",
                EnvironmentVariablesConfigurationProvider => "環境變數",
                _ => p.GetType().Name
            };
    }
    return null;
}
```

幾個設計上的考量：

- **密碼只印來源，不印內容。** 啟動訊息常常會進 log，log 又常常被複製到聊天室。
- **空字串當成沒設定。** 原本那個「移除密碼」的版本把值改成 `""`，程式讀得到鍵、讀不到值，最容易誤判成「有設定」。
- **找最後一個有值的來源。** .NET 的設定是後加入的蓋掉前面的，預設順序是 `appsettings.json`、`appsettings.{環境}.json`、user-secrets（只有 Development）、環境變數、命令列參數。從最後一個往前找，找到的就是程式實際用的那一個。
- **專案檔用 `Microsoft.NET.Sdk.Web`。** 這支示範雖然不是網站，但 Web SDK 內建 Hosting、設定與 user-secrets 的元件，不用另外裝 NuGet 套件。

分別用三種狀況執行（開發者電腦用 `dotnet run --no-launch-profile`，環境名稱用 `DOTNET_ENVIRONMENT` 指定）：

```figure caption="實際執行結果：舊設定檔與少設一個環境變數都在啟動時被擋下，設定齊全才通過" width="760"
<div style="font-family:var(--mono);font-size:13.5px;line-height:1.8;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD;font-family:var(--sans)">① 正式機，沿用舊的 appsettings.json（密碼寫在裡面）</div>
<div style="white-space:pre;color:#8FA3AD"><span style="display:inline-block;width:230px">設定</span><span style="display:inline-block;width:190px">值</span>來源</div>
<div style="white-space:pre"><span style="display:inline-block;width:230px">Smtp:Host</span><span style="display:inline-block;width:190px">smtp.example.com</span>appsettings.json</div>
<div style="white-space:pre"><span style="display:inline-block;width:230px">Notify:BatchSize</span><span style="display:inline-block;width:190px">50</span>appsettings.json</div>
<div style="white-space:pre;background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff"><span style="display:inline-block;width:230px">ConnectionStrings:Main</span><span style="display:inline-block;width:190px">（已設定，不顯示）</span>appsettings.json</div>
<div style="white-space:pre;background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff"><span style="display:inline-block;width:230px">Smtp:Password</span><span style="display:inline-block;width:190px">（已設定，不顯示）</span>appsettings.json</div>
<div style="color:#F0A79C">設定檢查未通過，程式不啟動：<br>&nbsp;&nbsp;- ConnectionStrings:Main 放在 appsettings.json，這個檔案會進版控<br>&nbsp;&nbsp;- Smtp:Password 放在 appsettings.json，這個檔案會進版控</div>
<div style="height:12px;border-bottom:1px dashed #3C5163;margin-bottom:12px"></div>
<div style="color:#8FA3AD;font-family:var(--sans)">② 正式機，新設定檔，但只設了 ConnectionStrings__Main</div>
<div style="white-space:pre"><span style="display:inline-block;width:230px">ConnectionStrings:Main</span><span style="display:inline-block;width:190px">（已設定，不顯示）</span>環境變數</div>
<div style="white-space:pre;background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff"><span style="display:inline-block;width:230px">Smtp:Password</span><span style="display:inline-block;width:190px">（缺少）</span>-</div>
<div style="color:#F0A79C">設定檢查未通過，程式不啟動：<br>&nbsp;&nbsp;- 缺少 Smtp:Password</div>
<div style="height:12px;border-bottom:1px dashed #3C5163;margin-bottom:12px"></div>
<div style="color:#8FA3AD;font-family:var(--sans)">③ 正式機，載入 order-notify.env</div>
<div style="white-space:pre"><span style="display:inline-block;width:230px">ConnectionStrings:Main</span><span style="display:inline-block;width:190px">（已設定，不顯示）</span>環境變數</div>
<div style="white-space:pre"><span style="display:inline-block;width:230px">Smtp:Password</span><span style="display:inline-block;width:190px">（已設定，不顯示）</span>環境變數</div>
<div style="color:#7FC4A8">設定檢查通過</div>
</div>
```

（圖是把程式輸出重排成表格；① 省略了 `Smtp:User`，② 和 ③ 省略了三個一般設定，它們都來自 `appsettings.json`。文字與數字與實際輸出相同。）

①、② 的結束代碼都是 1，③ 是 0。另外在開發者電腦用 Development 執行，兩個密碼的來源顯示為 `secrets.json`，檢查通過。

② 是最值得注意的情況：這台電腦上其實有 user-secrets，裡面也有 `Smtp:Password`，但 Production 不會載入它，所以照樣被擋下。如果沒有這個檢查，程式會正常啟動，等到第一封信要寄出去時才失敗。

## commit 之前再擋一次

啟動檢查管的是「執行的時候」，還要有人管「commit 的時候」。git 的 pre-commit hook 會在每次 commit 前執行，結束代碼不是 0 就取消這次 commit。這支腳本只看這次「新增的行」，用兩條規則找看起來像密碼的內容：

```bash
#!/usr/bin/env bash
# 只檢查這次 commit「新增的行」，擋下看起來像寫死密碼的內容
q="[\"']"
# 規則一：JSON、C#、PHP 的「關鍵字: 或 = 或 => 接著一段 4 字以上的字串」
p1="(password|pwd|secret|api_?key|token)[a-z_]*${q}?[[:space:]]*(:|=>|=)[[:space:]]*${q}[^\"']{4,}${q}"
# 規則二：連線字串裡的密碼欄位，值不加引號、以分號結尾
p2="(password|pwd)=[^;\"'[:space:]]{4,}"
hits=$(git diff --cached -U0 --no-color | grep -E '^\+[^+]' | grep -i -E -e "$p1" -e "$p2")
if [[ -n $hits ]]; then
  echo "pre-commit：這次的變更裡疑似有密碼，已停止 commit："
  echo "$hits" | sed 's/^/  /'
  echo "請改用 user-secrets 或環境變數；確定不是密碼，可用 git commit --no-verify 略過。"
  exit 1
fi
```

腳本放在 repo 的 `.githooks/pre-commit`，每個人 clone 之後執行一次 `git config core.hooksPath .githooks` 啟用。測試：把新密碼貼回 `appsettings.json`、同時新增一個讀設定的程式檔，一起 commit：

```text
$ git commit -m "先讓正式機能寄信"
pre-commit：這次的變更裡疑似有密碼，已停止 commit：
  +    "Password": "NewMail#1206"
  +    "Main": "Server=db01;Database=shop;User Id=notify;Password=NewPass#1206;"
請改用 user-secrets 或環境變數；確定不是密碼，可用 git commit --no-verify 略過。
```

讀設定的那一行 `var pwd = config["Smtp:Password"];`、空字串 `"Password": ""`，以及 Laravel 寫法的 `'password' => env('MAIL_PASSWORD')` 都沒有被擋，只單獨 commit 那個程式檔時可以正常完成。

這裡要先說清楚它的限制：

- **它只是提醒，不是保證。** hook 不會跟著 clone 自動啟用，`--no-verify` 也能略過。
- **規則越寬，誤擋越多。** 我第一版的規則沒有要求值要有引號，結果把啟動檢查程式裡的 `bool isSecret = secrets.Contains(key);` 也擋下來了；寫在 hook 註解裡的範例字串也會擋到 hook 自己。現在這版是調整過的，換到你的專案，還是要拿既有程式碼試跑，看會不會誤擋。
- 如果你用的程式碼託管平台有提供推送時的機密掃描，可以一起開；各平台的功能與方案不同，本文沒有測試。

## 要不要改寫歷史

密碼換掉之後，歷史裡的舊密碼已經沒有用了。改寫歷史解決的是另一件事：**之後才拿到 repo 的人**（例如這次的新外包，或日後要公開的作品）不會再看到舊密碼，也不會看出你的密碼長什麼樣子。

`git filter-repo` 可以把歷史中每一個版本裡的指定字串換掉。它要另外安裝（本文用 `pip install git-filter-repo`），而且官方建議在一份新的 clone 上執行：

```text
$ git clone -q --no-local OrderNotify OrderNotify-clean && cd OrderNotify-clean
$ printf 'Shop#2026db\nMail@pass88\n' > ../old-passwords.txt
$ git filter-repo --replace-text ../old-passwords.txt
$ git log --oneline
771b241 機密設定改由 user-secrets 與環境變數提供，啟動時檢查
9780b40 移除密碼，appsettings.json 不進版控
6486679 每批改成 100 筆
2271002 初版：訂單成立後寄通知信
$ git grep -c -F -f ../old-passwords.txt $(git rev-list --all)
$ echo $?
1
```

（`filter-repo` 本身的進度訊息省略。）改寫前，同一個 `git grep` 在兩個 commit 各找到 2 處；改寫後一處都沒有，原本的位置變成 `***REMOVED***`。

代價也在這裡看得到：**每一個 commit 的雜湊值都變了**（`24a1f7c` 變成 `2271002`）。這代表：

- 要用強制推送（force push）覆蓋遠端，這一步本文沒有實際執行。
- 其他人手上的 clone 要刪掉重新 clone，不然下次推送又會把舊歷史帶回去。
- 已經在別人手上的 clone、fork、備份，改寫不到。託管平台上的 fork 或 pull request 是否還留著舊 commit，各平台處理方式不同，本文沒有測試。

所以改寫歷史適合在「交接或公開之前、參與的人還少」的時候做，而且一定排在換密碼之後。

## 交接時，密碼怎麼移交

前面的 `secrets` 陣列，順便也成了一份「這個系統需要哪些機密設定」的清單。交接時：

1. **給清單，不給值。** repo 裡有 `appsettings.json` 和啟動檢查，對方一跑就知道缺哪些鍵。
2. **值另外給。** 不要貼在 Email、聊天室或 issue 裡；能讓對方自己在各服務後台建立自己的帳號更好。
3. **交接結束後再換一次。** 離開的人知道的密碼，全部換掉。完整的交接盤點，可以參考〈[外包說下個月不接了](https://hn83320589.github.io/wenda-studio/blog/outsourcer-handover-checklist/)〉。

## 結論

「把密碼刪掉、加進 .gitignore」只處理了現在這一版。完整的處理是四件事：

- **以前：** 歷史裡的密碼當成已外流，先換掉；要交接或公開，再用 `git filter-repo` 清掉。
- **現在：** 一般設定留在 `appsettings.json` 進版控，密碼在開發者電腦用 user-secrets、在正式機用權限 600 的環境變數檔。
- **執行時：** 程式啟動就檢查設定缺不缺、密碼是不是從會進版控的檔案來的，不對就不啟動。
- **以後：** pre-commit hook 在 commit 前提醒一次。

如果你手上的系統也有密碼寫在程式或設定檔裡、又不確定有誰拿過那份程式碼，問達工作室可以先幫你盤點有哪些密碼要換、各自放在哪，再把設定改成上線和交接都不用再擔心的樣子。

> 本文的 C# 啟動檢查（.NET SDK 8.0.134，Ubuntu 24.04，`Microsoft.NET.Sdk.Web` 專案，離線建置）、`dotnet user-secrets`、git 指令（git 2.43.0）、pre-commit hook、`git filter-repo`（a40bce548d2c）都在示範 repo 實際執行過，輸出與文中相同，部分輸出改成圖片重排、文字與數字未更動。示範 repo 與其中的密碼都是另外建立的假資料。正式機的環境變數檔以腳本模擬 systemd 的 `EnvironmentFile` 載入；systemd service 檔、強制推送、託管平台的 fork 與機密掃描、Windows 上的 user-secrets 都沒有實際執行或測試。
