---
title: LINE 登入上線兩個月，17 位老客人多了一個新帳號，點數還留在舊的：串 LINE Login 之前，先想好綁定、重複帳號和解除綁定
date: 2026-12-30
category: 開發實作
summary: 會員系統加上 LINE 登入後，「找不到綁定就建新帳號」讓老客人的點數和訂單分散在兩個帳號；改成「輸入電話就綁定」又讓知道電話的人能登入別人的帳號。這篇用示範情境把三種寫法並排執行，說明 LINE 登入回來之後拿得到什麼、綁定既有帳號為什麼要先證明、兩個唯一鍵怎麼擋住綁錯、解除綁定的限制，以及已經重複的帳號怎麼找出來、等客人驗證後再合併。C# 程式以 .NET 8、SQL 以 MariaDB 10.11 在沙盒實際執行過。
---

一家賣咖啡豆的網路小店，會員原本用電話加密碼登入，買東西會累積點數。11 月 1 日，網站加上「用 LINE 登入」，客人不用再記密碼，註冊數馬上多了起來。

到了 12 月底，客服陸續接到同一種電話：「我買了兩年，點數怎麼只剩 15 點？」查下去才發現，客人用 LINE 登入時，系統找不到這個 LINE 綁過誰，就直接開了一個新帳號。舊帳號上的 320 點還在，只是再也沒人登入它。

後台盤點的結果是：兩個月內多了 46 個只有 LINE 登入的帳號，其中 30 個在結帳時填了電話，這 30 個裡有 17 個和舊會員的電話一樣。這 17 組舊帳號上合計還有 3,820 點，新帳號上已經有 23 張訂單。另外 16 個帳號從沒填過電話，連「可能是誰」都對不出來。

有人提議：「那就讓客人用 LINE 登入後輸入電話，對到舊會員就自動綁起來。」這個做法能解決重複帳號，卻開了另一個洞。

以下的店家、姓名、電話、LINE user ID、日期都是虛構的示範情境。C# 程式在 Ubuntu 24.04 沙盒以 .NET 8（SDK 8.0.134）實際執行；SQL 在同一個沙盒的 MariaDB 10.11.14 實際執行。LINE 平台本身沒有串接（沙盒沒有 LINE Login channel），「LINE 登入回來」這一步用一個已經驗證過的 user ID 代替，下面會說明對應關係。

## 先弄清楚：LINE 登入回來之後，你手上有什麼

依 LINE 官方文件，後端驗證 ID token 之後拿到的是：

- `sub`：這位使用者的 user ID，文件範例長這樣：`U1234567890abcdef1234567890abcdef`
- `name`、`picture`：要求 `profile` scope 才有
- `email`：要先在 LINE Developers Console 申請 Email 權限（要上傳說明收集用途的畫面截圖），要求 `email` scope，而且使用者同意才拿得到

電話、生日、地址這些，文件寫明要另外申請 LINE Profile+，這是給企業用戶的選項。一般小店家串 LINE Login，能穩定拿到的只有 user ID 和顯示名稱。

所以「LINE 登入回來」的那一刻，系統只知道「這是某一個 LINE 使用者」，完全不知道他是不是老客人。接下來怎麼做，就是三種寫法的差別。

## 示範程式：三種寫法，同一組會員

示範程式用記憶體裡的兩個 `Dictionary` 代替資料表 `member_logins` 的兩個唯一鍵，後面會換成真的資料表：

```csharp
// 會員與登入方式。member_logins 的兩個唯一鍵，用兩個 Dictionary 模擬
public record Member(string Id, string Name, string? Phone, int Points, bool HasPassword);

public class Store
{
    public List<Member> Members { get; } = new();

    // uq_login_provider_user (provider, provider_user_id)：一個 LINE 帳號只能綁一位會員
    readonly Dictionary<(string Provider, string UserId), string> _byProviderUser = new();
    // uq_login_member_provider (member_id, provider)：一位會員只能綁一個 LINE 帳號
    readonly Dictionary<(string MemberId, string Provider), string> _byMemberProvider = new();

    public void AddLogin(string memberId, string provider, string userId)
    {
        if (_byProviderUser.ContainsKey((provider, userId)))
            throw new DuplicateKeyException("uq_login_provider_user");
        if (_byMemberProvider.ContainsKey((memberId, provider)))
            throw new DuplicateKeyException("uq_login_member_provider");
        _byProviderUser[(provider, userId)] = memberId;
        _byMemberProvider[(memberId, provider)] = userId;
        AuditLog.Add($"bind   {memberId} {provider} {userId}");
    }

    // 這位會員還剩幾種登入方式（密碼算一種，每個第三方登入算一種）
    public int LoginMethodCount(string memberId) =>
        (Get(memberId).HasPassword ? 1 : 0) + _byMemberProvider.Keys.Count(k => k.MemberId == memberId);

    // …（查詢、建立會員、解除綁定等方法略）
}
```

寫法 A 是很多教學範例的做法，寫法 B 是上面那個提議：

```csharp
// 寫法 A：找不到綁定就建立新會員
public class AutoCreateLogin(Store store)
{
    public string Login(string lineUserId, string displayName)
    {
        var memberId = store.FindMemberIdByLogin("line", lineUserId);
        if (memberId != null) return $"找到綁定，登入 {memberId}";

        var m = store.CreateMember(displayName, phone: null, hasPassword: false);
        store.AddLogin(m.Id, "line", lineUserId);
        return $"找不到綁定，建立新會員 {m.Id}（點數 {m.Points}）";
    }
}

// 寫法 B：請客人輸入電話，對到就直接綁定
public class PhoneMatchLogin(Store store)
{
    public string BindByPhone(string lineUserId, string phone)
    {
        var m = store.FindByPhone(phone);
        if (m == null) return "查無此電話";
        store.AddLogin(m.Id, "line", lineUserId);
        return $"綁定 {m.Id} {m.Name}，登入成功（點數 {m.Points:N0}）";
    }
}
```

會員資料只有兩位：M001 王小明（電話 0900-000-111，320 點）和 M002 陳太太（電話 0900-000-222，1,150 點），兩位都有設定密碼。`lineUserId` 代表後端驗證 ID token 之後拿到的 `sub`。

```figure caption="實際執行結果：寫法 A 讓王小明多了一個 0 點的帳號；寫法 B 讓知道電話的人直接登入陳太太的帳號" width="760"
<div style="font-family:var(--mono);font-size:13px;line-height:1.75;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere">
<div style="color:#8FA3AD">$ dotnet run</div>
<div style="color:#fff;font-weight:700">== 寫法 A：找不到綁定就建立新會員 ==</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">[1] 王小明第一次用 LINE 登入 → 找不到綁定，建立新會員 M003（點數 0）</div>
<div>[2] 王小明下次再用 LINE 登入 → 找到綁定，登入 M003</div>
<div>　　 會員數 3：M001 王小明 320 點、M002 陳太太 1150 點、M003 小明 0 點</div>
<div style="margin-top:10px;color:#fff;font-weight:700">== 寫法 B：輸入電話，對到就直接綁定 ==</div>
<div>[1] 王小明輸入 0900-000-111 → 綁定 M001 王小明，登入成功（點數 320）</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">[2] 另一個 LINE 輸入 0900-000-222 → 綁定 M002 陳太太，登入成功（點數 1,150）</div>
</div>
```

## 寫法 A 的問題：每一位老客人都會被當成新客人

寫法 A 本身沒有 bug，它做的就是程式寫的事：沒看過這個 LINE，就當成新會員。問題在於，上線 LINE 登入那天，所有老客人的 LINE 都是「沒看過的」。

而且第二次登入時，系統找到的是 M003。從此王小明每次用 LINE 登入都進 M003，M001 的點數和訂單紀錄就這樣被留在原地。客人自己通常不會發現，直到哪天想用點數折抵。

開頭那份盤點，就是在寫法 A 跑了兩個月之後的資料上查出來的（資料是程式產生的虛構資料：120 位舊會員，11 月起新增 46 個 LINE 帳號）：

```sql
-- 只有 LINE 登入的帳號，結帳時填的電話和比它早建立的會員相同
SELECT n.id AS line_member, DATE(n.created_at) AS created,
       o.id AS old_member, o.points AS old_points, n.points AS new_points,
       (SELECT COUNT(*) FROM orders WHERE member_id = n.id) AS new_orders
FROM members n
JOIN member_logins l ON l.member_id = n.id AND l.provider = 'line'
JOIN members o ON o.phone = n.phone AND o.id <> n.id
             AND o.created_at < n.created_at AND o.merged_into IS NULL
WHERE n.password_hash IS NULL AND n.merged_into IS NULL
ORDER BY n.created_at;
```

```figure caption="實際執行結果（節錄）：46 個只有 LINE 的帳號，16 個沒填電話；有填的 30 個裡，17 個和舊會員同一支電話（17 列只列出前 8 列）" width="760"
<div style="font-family:var(--mono);font-size:13px;line-height:1.6;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;white-space:pre;overflow-x:auto"><div style="color:#8FA3AD">MariaDB [shop]&gt; source summary.sql</div><div>+-----------+----------+-----------+
| line_only | no_phone | has_phone |
+-----------+----------+-----------+
|        46 |       16 |        30 |
+-----------+----------+-----------+</div><div style="color:#8FA3AD;margin-top:8px">MariaDB [shop]&gt; source find_dup.sql</div><div>+-------------+------------+------------+------------+------------+------------+
| line_member | created    | old_member | old_points | new_points | new_orders |
+-------------+------------+------------+------------+------------+------------+</div><div style="background:rgba(217,164,65,.22);margin:0 -12px;padding:0 12px;color:#fff">|         158 | 2026-11-06 |         63 |        320 |         15 |          1 |</div><div>|         128 | 2026-11-10 |        107 |        320 |         18 |          2 |
|         150 | 2026-11-11 |         88 |          0 |         30 |          2 |
|         163 | 2026-11-14 |         19 |        120 |         17 |          1 |
|         141 | 2026-11-17 |         10 |          0 |         18 |          1 |
|         165 | 2026-11-18 |         65 |         50 |          2 |          1 |
|         153 | 2026-11-28 |         51 |        320 |          4 |          1 |
|         160 | 2026-12-02 |         94 |        320 |         19 |          2 |</div><div style="color:#8FA3AD">…（其餘 9 列略）</div><div>+-------------+------------+------------+------------+------------+------------+</div></div>
```

查詢結果共 17 列，`old_points` 加起來是 3,820 點，`new_orders` 加起來是 23 張，開頭的數字就是這樣來的。

要注意這只是**候選名單**。同一支電話不一定是同一個人，家裡共用一支市話或手機的情況很常見。另外 16 個沒填電話的帳號，這個查詢根本找不到。

## 寫法 B 的問題：電話是大家都知道的資訊

寫法 B 解決了重複帳號：王小明輸入自己的電話，就綁回 M001。但同一段程式也讓「另一個 LINE」輸入陳太太的電話，直接登入一個有 1,150 點的帳號，還看得到她的訂單、地址。

電話印在名片上、寫在出貨單上、親戚朋友都知道。寫法 B 等於把「知道電話」當成密碼。改用 Email 比對也一樣：Email 一樣是別人可能知道的資訊，而且前面提過，LINE 給不給 Email 要看權限申請和使用者同意，不是每次都拿得到。

不管是電話還是 Email，對到既有會員時能做的只有一件事：**提示**客人「你可能已經是會員」，然後請他證明那個帳號是他的。

## 寫法 C：找不到綁定就問，要綁既有帳號先證明

寫法 C 把「找不到綁定」拆成兩條路，讓客人自己選。選「我已經是會員」時，驗證碼寄到**資料庫裡那個會員的電話**，收得到簡訊的人才綁得上：

```csharp
// 寫法 C：找不到綁定時讓客人選；要綁既有帳號，先證明帳號是自己的
public class VerifiedBindLogin(Store store, FakeSms sms, Random rng)
{
    const int MaxAttempts = 5;
    static readonly TimeSpan CodeLifetime = TimeSpan.FromMinutes(10);

    record Pending(string MemberId, string Code, DateTime ExpiresAt, int Attempts);
    readonly Dictionary<string, Pending> _pending = new();   // key：lineUserId

    public string Login(string lineUserId)
    {
        var memberId = store.FindMemberIdByLogin("line", lineUserId);
        return memberId != null
            ? $"找到綁定，登入 {memberId}"
            : "找不到綁定 → 顯示「第一次來」／「我已經是會員」";
    }

    // 「第一次來」：才建立新會員
    public string CreateNew(string lineUserId, string displayName)
    {
        if (store.FindMemberIdByLogin("line", lineUserId) != null)
            return "拒絕：這個 LINE 已經綁定其他會員";       // 例如按了上一頁又按一次「第一次來」
        var m = store.CreateMember(displayName, phone: null, hasPassword: false);
        return Bind(m.Id, lineUserId, $"建立新會員 {m.Id}，只有 LINE 登入");
    }

    // 「我已經是會員」：輸入電話，驗證碼寄到「資料庫裡那支電話」
    public string StartBind(string lineUserId, string phone, DateTime now)
    {
        var m = store.FindByPhone(phone);
        if (m != null)
        {
            var code = rng.Next(0, 1_000_000).ToString("000000");
            _pending[lineUserId] = new Pending(m.Id, code, now + CodeLifetime, 0);
            sms.Send(m.Phone!, $"驗證碼 {code}，10 分鐘內有效");
        }
        // 有沒有這支電話，回覆都一樣，避免被拿來試哪些電話是會員
        return "如果這支電話是會員，驗證碼已寄出";
    }

    public string ConfirmBind(string lineUserId, string code, DateTime now)
    {
        if (!_pending.TryGetValue(lineUserId, out var p)) return "沒有進行中的綁定";
        if (now > p.ExpiresAt) { _pending.Remove(lineUserId); return "驗證碼已過期，請重新申請"; }
        if (code != p.Code)
        {
            p = p with { Attempts = p.Attempts + 1 };
            if (p.Attempts >= MaxAttempts) { _pending.Remove(lineUserId); return $"錯誤 {p.Attempts} 次，這組驗證碼作廢"; }
            _pending[lineUserId] = p;
            return $"驗證碼錯誤（第 {p.Attempts} 次）";
        }
        _pending.Remove(lineUserId);
        return Bind(p.MemberId, lineUserId, $"驗證成功，綁定 {p.MemberId}");
    }

    string Bind(string memberId, string lineUserId, string okMessage)
    {
        try
        {
            store.AddLogin(memberId, "line", lineUserId);
            return okMessage;
        }
        catch (DuplicateKeyException e) when (e.Key == "uq_login_provider_user")
        {
            return "拒絕：這個 LINE 已經綁定其他會員";
        }
        catch (DuplicateKeyException e) when (e.Key == "uq_login_member_provider")
        {
            return "拒絕：這位會員已經綁定另一個 LINE，請先解除原本的綁定";
        }
    }

    // 解除綁定：不能拿掉最後一種登入方式
    public string Unbind(string memberId)
    {
        if (!store.HasLogin(memberId, "line")) return "沒有綁定 LINE";
        if (store.LoginMethodCount(memberId) <= 1)
            return "拒絕：LINE 是這位會員唯一的登入方式，請先設定密碼";
        store.RemoveLogin(memberId, "line");
        return $"已解除 {memberId} 的 LINE 綁定，剩 {store.LoginMethodCount(memberId)} 種登入方式";
    }
}
```

`FakeSms` 只記錄簡訊寄到哪支電話、內容是什麼，示範程式從裡面讀出驗證碼，代表「王小明看了自己的手機」。驗證碼用固定種子的 `Random` 產生，方便重現；正式環境要改用 `RandomNumberGenerator`。

```figure caption="實際執行結果：收得到簡訊的人才綁得上；猜 5 次就作廢；兩個唯一鍵擋住「一個 LINE 綁兩人」和「一人綁兩個 LINE」" width="820"
<div style="font-family:var(--mono);font-size:13px;line-height:1.75;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere">
<div style="color:#fff;font-weight:700">== 寫法 C：要綁既有帳號，驗證碼寄到資料庫裡的那支電話 ==</div>
<div>[1] 王小明第一次用 LINE 登入 → 找不到綁定 → 顯示「第一次來」／「我已經是會員」</div>
<div>[2] 王小明選「我已經是會員」輸入 0900-000-111 → 如果這支電話是會員，驗證碼已寄出</div>
<div style="background:rgba(47,127,120,.35);border-left:3px solid #6CC0B5;margin:0 -12px;padding:0 9px;color:#fff">[3] 王小明輸入手機收到的 174851 → 驗證成功，綁定 M001</div>
<div>[4] 王小明下次再用 LINE 登入 → 找到綁定，登入 M001</div>
<div>[5] 另一個 LINE 輸入 0900-000-222 → 如果這支電話是會員，驗證碼已寄出</div>
<div>　　 簡訊寄到：0900-000-222（陳太太的手機）</div>
<div>[6.1] 猜 383220 → 驗證碼錯誤（第 1 次）</div>
<div style="color:#8FA3AD">　…（6.2～6.4 略）</div>
<div style="background:rgba(47,127,120,.35);border-left:3px solid #6CC0B5;margin:0 -12px;padding:0 9px;color:#fff">[6.5] 猜 366433 → 錯誤 5 次，這組驗證碼作廢</div>
<div>[7] 另一個 LINE 輸入不存在的 0900-000-999 → 如果這支電話是會員，驗證碼已寄出</div>
<div>[8] 新客人用 LINE 登入 → 找不到綁定 → 顯示「第一次來」／「我已經是會員」</div>
<div>[9] 新客人選「第一次來」→ 建立新會員 M003，只有 LINE 登入</div>
<div style="background:rgba(217,164,65,.22);border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;color:#fff">[10] 王小明按上一頁，又按了「第一次來」→ 拒絕：這個 LINE 已經綁定其他會員</div>
<div>[11] 王小明用新的 LINE 帳號申請綁定 M001 → 如果這支電話是會員，驗證碼已寄出</div>
<div style="background:rgba(217,164,65,.22);border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;color:#fff">[12] 輸入手機收到的驗證碼 → 拒絕：這位會員已經綁定另一個 LINE，請先解除原本的綁定</div>
<div>[13] 陳太太申請驗證碼，20 分鐘後才輸入 → 如果這支電話是會員，驗證碼已寄出 → 驗證碼已過期，請重新申請</div>
</div>
```

幾個細節值得逐一看：

- **[5] 到 [6.5]**：另一個人輸入陳太太的電話，簡訊寄到陳太太手上，他只能猜。6 位數字猜 5 次就作廢，要硬猜成功的機率很低。示範程式只限制了「每組驗證碼的錯誤次數」，正式上線還要加「同一支電話、同一個 LINE 帳號每小時能申請幾次」，否則對方可以一直重新申請、一直猜，還順便把簡訊費刷上去。這部分示範程式沒有寫。
- **[7]**：輸入不存在的電話，回覆和 [5] 一模一樣。如果回「查無此電話」，這個畫面就變成「哪些電話是會員」的查詢工具。
- **[10]**：客人按上一頁再按一次「第一次來」，或連點兩下，就會想替同一個 LINE 再開一個帳號。程式先查一次，資料庫的唯一鍵再擋一次（後面的 SQL 會實際撞給你看）。
- **[11]、[12]**：王小明換手機時沒有移轉 LINE，重新註冊了一個 LINE 帳號。對系統來說那是另一個 LINE 使用者，user ID 也不一樣。M001 已經綁了舊的 LINE，所以被擋下來。他要先用密碼登入、解除舊的綁定，下一節會跑這一段。

除了簡訊驗證碼，「用原本的密碼登入一次」也是一種證明方式，而且不花簡訊費；示範程式只寫了簡訊這一種。如果 LINE 有給 Email，而且和某位會員的 Email 相同，可以拿來提示「這個 Email 好像已經是會員，要不要登入原本的帳號綁定？」，一樣不要直接綁。

整個登入回來之後的判斷，畫成流程是這樣：

```mermaid caption="寫法 C：LINE 登入回來之後，只有「找到綁定」才直接登入；其他情況都讓客人選，而且綁既有帳號一定要先證明"
flowchart TD
    A["後端驗證 ID token<br/>取得 sub（user ID）"] --> B{"member_logins<br/>有這個 sub 嗎？"}
    B -->|"有"| C["登入那位會員"]
    B -->|"沒有"| D{"客人選"}
    D -->|"第一次來"| E["建立會員＋新增綁定<br/>（同一個交易）"]
    D -->|"我已經是會員"| F{"怎麼證明"}
    F -->|"簡訊"| G["輸入電話，驗證碼寄到<br/>資料庫裡那位會員的電話"]
    F -->|"原本的密碼"| P["用原本的帳號密碼<br/>登入一次"]
    G --> H{"10 分鐘內輸入正確？<br/>錯誤未滿 5 次？"}
    P --> J
    H -->|"否"| I["作廢，需重新申請<br/>（申請次數有上限）"]
    H -->|"是"| J{"兩個唯一鍵<br/>都沒有衝突？"}
    J -->|"是"| K["新增綁定、寫紀錄<br/>登入那位會員"]
    J -->|"否"| L["拒絕，說明原因<br/>（已綁別人／已綁別的 LINE）"]
```

## 資料表：兩個唯一鍵把規則交給資料庫

示範程式裡的兩個 `Dictionary`，換成資料表就是兩個唯一鍵。程式裡先查一次是為了給客人看得懂的訊息，真正保證規則的是資料庫：兩個請求同時進來時，程式的「先查」兩邊都會查到「沒有」，只有唯一鍵擋得住。

```sql
CREATE TABLE members (
  id            INT AUTO_INCREMENT PRIMARY KEY,
  name          VARCHAR(50)  NOT NULL,
  phone         VARCHAR(20)  NULL,
  password_hash VARCHAR(255) NULL,          -- NULL 表示沒有設定密碼
  points        INT          NOT NULL DEFAULT 0,
  merged_into   INT          NULL,          -- 合併後指向保留的帳號
  created_at    DATETIME     NOT NULL,
  KEY ix_members_phone (phone)
);

CREATE TABLE member_logins (
  id               INT AUTO_INCREMENT PRIMARY KEY,
  member_id        INT         NOT NULL,
  provider         VARCHAR(20) NOT NULL,    -- 'line'
  provider_user_id VARCHAR(64) NOT NULL,    -- 後端驗證 ID token 後取得的 sub
  channel_id       VARCHAR(20) NOT NULL,    -- 從哪個 LINE Login channel 取得
  created_at       DATETIME    NOT NULL,
  UNIQUE KEY uq_login_provider_user  (provider, provider_user_id),
  UNIQUE KEY uq_login_member_provider (member_id, provider),
  CONSTRAINT fk_login_member FOREIGN KEY (member_id) REFERENCES members(id)
);

CREATE TABLE member_login_events (
  id               INT AUTO_INCREMENT PRIMARY KEY,
  member_id        INT         NOT NULL,
  action           VARCHAR(10) NOT NULL,    -- bind / unbind / merge
  provider         VARCHAR(20) NOT NULL,
  provider_user_id VARCHAR(64) NOT NULL,
  note             VARCHAR(200) NULL,
  created_at       DATETIME    NOT NULL
);
```

幾個設計上的選擇：

- **LINE 的 user ID 不要放在 `members` 表的欄位裡。** 獨立一張 `member_logins`，之後加 Google 登入、Apple 登入，就是多一列，不用改 `members`。
- **`uq_login_member_provider` 要不要加，看你的規則。** 本文的規則是「一位會員只綁一個 LINE」，這樣客服查問題時不會遇到「這個帳號到底是哪個 LINE 在登入」。如果你的店允許一個帳號綁多個 LINE（例如夫妻共用一個會員），就拿掉這個唯一鍵，但解除綁定的畫面要讓客人看得出是哪一個。
- **`channel_id` 現在看起來多餘**，下面講 provider 時就知道為什麼要存。
- **「第一次來」的建立會員和新增綁定，要放在同一個交易裡。** 否則唯一鍵擋下綁定時，會留下一個沒有任何登入方式的空帳號。
- **`member_login_events` 只增不改。** 綁定、解除、合併都寫一筆。客人說「我沒有綁過這個 LINE」時，這張表是唯一能回答的地方。

## 解除綁定：不能拿掉最後一種登入方式

一位會員可能處在三種狀態，解除綁定時要看他還剩什麼：

```figure caption="帳號的三種狀態：只有 LINE 的帳號不能直接解除，要先補上另一種登入方式" width="760"
<div style="font-family:var(--sans);font-size:15px;line-height:1.6;color:#1B2B3A;background:#FFFFFF;padding:18px 10px">
<div style="display:flex;gap:14px;flex-wrap:wrap;justify-content:center;align-items:stretch">
  <div style="flex:1 1 200px;max-width:230px;border:2px solid #2F7F78;border-radius:10px;padding:12px 14px">
    <div style="font-weight:700;color:#2F7F78">只有密碼</div>
    <div style="font-size:13px;color:#5A6B75;margin:4px 0 8px">LINE 登入上線前的老會員</div>
    <div style="font-size:13px">可以：綁定 LINE（先證明是本人）</div>
  </div>
  <div style="flex:1 1 200px;max-width:230px;border:2px solid #2F7F78;border-radius:10px;padding:12px 14px;background:#EEF3F2">
    <div style="font-weight:700;color:#2F7F78">密碼＋LINE</div>
    <div style="font-size:13px;color:#5A6B75;margin:4px 0 8px">老會員綁定 LINE 之後</div>
    <div style="font-size:13px">可以：解除 LINE，回到「只有密碼」</div>
    <div style="font-size:13px">換 LINE 帳號：先解除，再綁新的</div>
  </div>
  <div style="flex:1 1 200px;max-width:230px;border:2px solid #C9861F;border-radius:10px;padding:12px 14px;background:#F6F1E8">
    <div style="font-weight:700;color:#A86D12">只有 LINE</div>
    <div style="font-size:13px;color:#5A6B75;margin:4px 0 8px">用 LINE 第一次來的新會員</div>
    <div style="font-size:13px">可以：設定密碼，變成「密碼＋LINE」</div>
    <div style="font-size:13px;color:#B03A2E;font-weight:700">不可以：直接解除 LINE</div>
  </div>
</div>
<div style="margin-top:14px;font-size:13px;color:#5A6B75;text-align:center">解除綁定時刪掉 member_logins 那一列，讓這個 LINE 之後可以綁到別的帳號；member_login_events 留下 unbind 紀錄</div>
</div>
```

示範程式的解除綁定段落，接在上面寫法 C 的執行之後，同一份資料：

```text
== 解除綁定 ==
[1] M003 阿華（只有 LINE）解除 LINE → 拒絕：LINE 是這位會員唯一的登入方式，請先設定密碼
[2] M001 王小明（密碼＋LINE）解除 LINE → 已解除 M001 的 LINE 綁定，剩 1 種登入方式
[3] 王小明再用舊的 LINE 登入 → 找不到綁定 → 顯示「第一次來」／「我已經是會員」
[4] 王小明用新的 LINE 申請綁定 M001 → 如果這支電話是會員，驗證碼已寄出 → 驗證成功，綁定 M001

綁定紀錄：
  bind   M001 line U0ming
  bind   M003 line U0newbie
  unbind M001 line U0ming
  bind   M001 line U0ming2
會員數 3：M001 王小明 320 點、M002 陳太太 1150 點、M003 阿華 0 點
```

[1] 如果放行，阿華的帳號就再也登不進去，點數和訂單變成沒人能用的資料。[2] 到 [4] 是前面王小明換 LINE 的後續：用密碼登入、解除舊的、綁新的，綁定紀錄把整個過程留了下來。

解除綁定時，本文選擇刪掉 `member_logins` 那一列，而不是加一個「已解除」欄位。保留那一列的話，唯一鍵還在，這個 LINE 就永遠不能綁到別的帳號；歷史交給 `member_login_events` 就好。

## 已經重複的帳號：先找候選，等客人自己來驗證再合併

回到開頭那 17 組。電話相同只是候選，不能後台直接合併：萬一 158 號其實是 63 號會員的女兒，合併等於把她的訂單、地址交給媽媽的帳號。

比較穩當的做法是：在「只有 LINE」的帳號登入後，顯示一行「如果你原本就是會員，可以在這裡把舊帳號的點數和訂單合併過來」，客人點下去，走和寫法 C 一樣的驗證（驗證碼寄到舊帳號的電話，或用舊帳號的密碼登入）。驗證通過，才執行合併。那 16 個沒填電話的帳號，也只能靠這個入口找回舊帳號。

合併本身要在一個交易裡做完，任何一步失敗就全部退回：

```sql
DELIMITER //
CREATE PROCEDURE merge_line_member(IN p_old INT, IN p_new INT, IN p_note VARCHAR(200))
BEGIN
  DECLARE EXIT HANDLER FOR SQLEXCEPTION
  BEGIN
    ROLLBACK;
    RESIGNAL;                      -- 原本的錯誤照樣丟回去
  END;

  START TRANSACTION;
  -- 鎖住兩個帳號，確認都還沒被合併過
  IF (SELECT COUNT(*) FROM members
      WHERE id IN (p_old, p_new) AND merged_into IS NULL FOR UPDATE) <> 2 THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'account not found or already merged';
  END IF;

  UPDATE orders SET member_id = p_old WHERE member_id = p_new;
  UPDATE members o JOIN members n ON n.id = p_new
     SET o.points = o.points + n.points
   WHERE o.id = p_old;
  -- 舊帳號如果已經綁了別的 LINE，這一句會撞 uq_login_member_provider，整筆 rollback
  UPDATE member_logins SET member_id = p_old WHERE member_id = p_new AND provider = 'line';
  UPDATE members SET points = 0, merged_into = p_old WHERE id = p_new;
  INSERT INTO member_login_events (member_id, action, provider, provider_user_id, note, created_at)
  SELECT p_old, 'merge', provider, provider_user_id, CONCAT('from ', p_new, ': ', p_note), NOW()
    FROM member_logins WHERE member_id = p_old AND provider = 'line';
  COMMIT;
END//
DELIMITER ;
```

新帳號不刪除，只標記 `merged_into`。訂單、發票、客服紀錄可能還有地方記著舊的會員編號，留著它才查得回去。如果你的點數是用流水帳記的，合併時改成寫一筆「轉出」、一筆「轉入」，不要直接改餘額。

```figure caption="實際執行結果：63／158 合併成功，訂單、點數、LINE 綁定都移到 63；107 已綁別的 LINE 時，合併撞到唯一鍵，訂單與點數都沒有被動到" width="820"
<div style="font-family:var(--mono);font-size:13px;line-height:1.55;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;white-space:pre;overflow-x:auto"><div style="color:#8FA3AD">-- 合併前</div><div>+-----+--------+-------------+--------+--------+
| id  | points | merged_into | orders | logins |
+-----+--------+-------------+--------+--------+
|  63 |    320 |        NULL |      0 |      0 |
| 158 |     15 |        NULL |      1 |      1 |
+-----+--------+-------------+--------+--------+</div><div style="color:#8FA3AD;margin-top:6px">CALL merge_line_member(63, 158, 'sms verified');   -- 合併後</div><div>+-----+--------+-------------+--------+--------+
| id  | points | merged_into | orders | logins |
+-----+--------+-------------+--------+--------+</div><div style="background:rgba(47,127,120,.35);margin:0 -12px;padding:0 12px;color:#fff">|  63 |    335 |        NULL |      1 |      1 |
| 158 |      0 |          63 |      0 |      0 |</div><div>+-----+--------+-------------+--------+--------+</div><div style="color:#8FA3AD;margin-top:10px">-- 107 先綁了另一個 LINE，再合併 128</div><div>CALL merge_line_member(107, 128, 'sms verified')</div><div style="background:rgba(176,58,46,.38);margin:0 -12px;padding:0 12px;color:#fff">ERROR 1062 (23000) at line 5: Duplicate entry '107-line' for key 'uq_login_member_provider'</div><div>+-----+--------+-------------+--------+--------+
| id  | points | merged_into | orders | logins |
+-----+--------+-------------+--------+--------+
| 107 |    320 |        NULL |      2 |      1 |
| 128 |     18 |        NULL |      2 |      1 |
+-----+--------+-------------+--------+--------+</div><div style="color:#8FA3AD;margin-top:10px">CALL merge_line_member(63, 158, 'again');</div><div style="background:rgba(217,164,65,.22);margin:0 -12px;padding:0 12px;color:#fff">ERROR 1644 (45000) at line 1: account not found or already merged</div></div>
```

第二段是故意製造的失敗：107 號先綁了另一個 LINE，再把 128 號合併進來。`UPDATE member_logins` 那一句撞到唯一鍵，前面已經執行的「訂單移過去、點數加過去」全部退回。合併前 107 有 2 張訂單、128 有 2 張，失敗之後還是 2 張和 2 張，點數也沒變（合併前的查詢結果在執行紀錄裡，圖上省略）。如果沒有交易，就會出現訂單移過去了、LINE 綁定卻還在舊帳號的半套狀態。

這種情況要讓客人選：保留哪一個 LINE。客人決定之後，先解除另一個，再合併。

最後一個錯誤是重複合併：同一組帳號再合併一次，procedure 在一開始就擋下來。直接用 SQL 把 63 號的 LINE 再塞給 1 號會員，也會得到 `Duplicate entry ... for key 'uq_login_provider_user'`。

## 兩件跟 LINE 本身有關、上線前要確認的事

### 後端只相信 token，不相信前端傳來的 user ID

如果你的頁面是 LIFF（在 LINE 裡打開的網頁），前端用 `liff.getProfile()` 就拿得到 user ID，很容易直接把它送給後端：「我是 U1234…，請幫我登入」。LINE 的 LIFF 文件特別用警告框寫了不要這樣做：不要把 `liff.getProfile()`、`liff.getDecodedIDToken()` 拿到的資料送到伺服器，要送 `liff.getIDToken()` 拿到的 ID token（或 access token），由伺服器向 LINE 驗證。

原因很直接：user ID 只是一串字，任何人都可以在請求裡改成別人的。後端要做的是把 ID token 和自己的 channel ID 送到 `POST https://api.line.me/oauth2/v2.1/verify`，驗證通過才用回傳的 `sub`；文件列出的錯誤包含 token 過期、`aud` 和 channel ID 不符、`nonce` 不符等。本文的示範程式裡，`lineUserId` 就代表這一步驗證之後的 `sub`。這一段本文沒有實際呼叫 LINE 的 API。

### user ID 是依 provider 發的，channel 建了就不能換 provider

LINE 文件寫明：同一位使用者，在不同 provider 底下拿到的 user ID 不同；同一個 provider 底下，不管是 LINE Login channel 還是 Messaging API channel，拿到的都一樣。而且 channel 建立之後，不能移到別的 provider。

這代表一件事：哪天你在另一個 provider 底下重開一個 LINE Login channel（例如換了負責的廠商，對方在自己的帳號底下建），所有客人的 user ID 都會變，`member_logins` 裡的資料一夕之間全部對不上。示範程式模擬了這個情況：

```text
== 換了 provider：同一個人拿到不同的 user ID ==
[A] 改用新 provider 的 channel 登入 → 找不到綁定，建立新會員 M004（點數 0），會員數 4
[C] 改用新 provider 的 channel 登入 → 找不到綁定 → 顯示「第一次來」／「我已經是會員」，會員數 2
```

寫法 A 會替每一位客人再開一個帳號；寫法 C 至少不會亂開，但每個人都要重新驗證一次。最好的做法是一開始就把 LINE Login channel 和官方帳號的 Messaging API channel 建在同一個、由店家自己掌握的 provider 底下。`member_logins.channel_id` 就是為了這種時候：哪些綁定是從哪個 channel 來的，查得出來。

## 學到什麼

- **LINE 登入回來，系統只知道「這是某個 LINE 使用者」。** 一般串接能穩定拿到的只有 user ID 和顯示名稱，電話要另外申請，Email 要申請權限且使用者同意。
- **找不到綁定，不要直接建新帳號。** 讓客人選「第一次來」或「我已經是會員」，否則上線那天起，每一位老客人都會被當成新客人。
- **電話、Email 只能拿來提示，不能拿來綁定。** 綁既有帳號一定要先證明：驗證碼寄到資料庫裡的電話，或用原本的密碼登入一次。
- **兩個唯一鍵把規則交給資料庫。** 一個 LINE 只綁一位會員、一位會員只綁一個 LINE，程式的「先查」只是為了給看得懂的訊息。
- **不能解除最後一種登入方式。** 只有 LINE 的帳號要先設定密碼；解除時刪掉綁定，紀錄另外留。
- **已經重複的帳號，先找候選，等客人自己來驗證再合併。** 合併在一個交易裡做完，舊帳號標記、不刪除。
- **後端只相信驗證過的 token；channel 建在店家自己的 provider 底下。**

如果你的系統已經上了 LINE 登入，客服開始接到「點數不見」「怎麼登入到別人的帳號」這類電話，問達工作室可以先把重複帳號和綁定紀錄盤點出來，再把登入回來之後的流程、資料表的唯一鍵和合併程序補上。

> 本文的 C# 示範程式在 Ubuntu 24.04 沙盒（.NET SDK 8.0.134）實際執行，文中的程式碼與執行時相同（`Store` 類別省略了查詢與解除綁定等方法，執行情境的主程式未列出），輸出為實際輸出，圖中「略」的部分為整理時刪去。SQL 在同一沙盒的 MariaDB 10.11.14 實際執行，會員、訂單與 LINE user ID 都是程式產生的虛構資料；17 列的點數與訂單合計是用 Python 加總實際輸出算出來的。LINE 平台沒有實際串接：ID token 驗證、Email 權限、LINE Profile+、user ID 依 provider 發放、LIFF 不要把 profile 送到伺服器等說明，取自 LINE Developers 官方文件，沒有在本文環境執行。驗證碼申請次數上限、同一支電話對到多位會員時的處理、「用原本的密碼登入後綁定」都沒有寫進示範程式。
