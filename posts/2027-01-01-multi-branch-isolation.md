---
title: C 店試營運前一天，明日提醒名單有 11 筆，C 店自己只有 2 筆：同一套系統給多家分店用，資料、設定、權限怎麼隔開
date: 2027-01-01
category: 開發實作
summary: 系統從一家店擴到多家店，最常見的做法是在資料表加 branch_id、查詢一個一個補條件、不同的規則用 if 判斷分店。第三家店一開，忘了帶條件的查詢和寫死的規則會一起冒出來。這篇用示範情境說明哪些資料屬於分店、查詢和寫入怎麼集中從一個分店範圍開始、外鍵怎麼把 branch_id 一起比對、設定表與啟動檢查、權限每次重查，以及一組新增資料表時會先失敗的隔離測試。C# 以 .NET 8、SQL 以 MariaDB 10.11 在沙盒實際執行過。
---

一家寵物美容店，A 店開了五年，線上預約、會員和簡訊提醒都在同一套系統裡。前年開 B 店時，工程師在預約表加了 `branch_id` 欄位，查詢一支一支補上分店條件；B 店營業到比較晚、只開放兩週內的預約，就在程式裡加 `if (branchId == 2)`。

今年 C 店 10 月 15 日試營運。前一天下午，店長用 C 店的帳號打開「明日提醒名單」準備發簡訊，名單上有 11 筆。C 店明天只有 2 筆預約，另外 9 筆是 A 店和 B 店的客人。如果照名單按下發送，這 9 位客人會收到一封從 C 店發出、時間地點都不對的提醒。

再往下測，線上預約也有三個地方不對：客人可以訂到 19:30 的時段（C 店 19:00 打烊）、可以選貓咪美容（C 店沒有貓咪美容師）、可以訂 30 天後（C 店只開放 21 天內）。

這兩類問題都在開第二家店的時候就埋下了：一類是資料靠每支查詢自己記得隔開，一類是分店的規則寫在程式裡。第三家店只是讓它們一起浮出來。

以下的店家、分店、帳號、寵物名稱、日期都是虛構的示範情境。C# 程式在 Ubuntu 24.04 沙盒以 .NET 8（SDK 8.0.134）實際執行，資料放在記憶體裡的 `List` 代替資料表；SQL 在同一個沙盒的 MariaDB 10.11.14 實際執行。文中有提到 EF Core 的地方只引用官方文件，沒有在本文環境執行（沙盒連不到 NuGet，裝不了套件），會另外標示。

## 先分清楚：哪些資料屬於分店，哪些全連鎖共用

動程式之前，先把每張表歸到下面三類之一。這一步沒做，後面每個人對「這張表要不要帶分店」的判斷都會不一樣。

| 類型 | 例子 | 怎麼放 |
| --- | --- | --- |
| 分店資料 | 預約、美容師、簡訊紀錄、候補名單 | 每一列都有 `branch_id`，查詢與寫入一律帶分店 |
| 全連鎖共用 | 會員、服務項目、分店清單 | 沒有 `branch_id`，資料表註解寫明共用 |
| 共用但分店可不同 | 打烊時間、可預約天數、功能開關 | 連鎖一份預設值，分店只存和預設不一樣的 |

其中「會員要不要全連鎖共用」是經營上的決定：客人在 A 店累積的點數能不能在 C 店用、C 店店員看不看得到客人在 A 店的消費紀錄。這題先問清楚老闆再動手，資料表做下去之後再改，要搬的資料和要改的查詢都很多。示範情境選的是共用：客人可以到任何一家店預約。

## 查詢一律從分店範圍開始：別靠每個人記得寫條件

原本的寫法，是每個查詢方法自己收一個 `branchId`、自己寫條件。「明日提醒名單」是後來加的功能，從「某天的預約」複製過來改日期，分店條件就在改的時候一起被刪掉了：

```csharp
// 寫法 A：每個查詢自己帶分店條件
public class AppointmentQueriesA(Db db)
{
    public List<Appointment> ForDay(int branchId, DateOnly day) =>
        db.Set<Appointment>()
          .Where(a => a.BranchId == branchId && DateOnly.FromDateTime(a.StartAt) == day)
          .ToList();

    // 後來加的「明日提醒名單」：複製上一個方法改日期，分店條件一起被刪掉了
    public List<Appointment> ReminderList(int branchId, DateOnly today) =>
        db.Set<Appointment>()
          .Where(a => DateOnly.FromDateTime(a.StartAt) == today.AddDays(1))
          .ToList();
}
```

這種錯誤很難在開發時發現：A 店一家店的時候，有沒有分店條件結果都一樣；兩家店時，B 店的預約少，混進來的幾筆也不一定有人注意。

改法是把分店條件集中到一個地方。查詢和寫入都從 `BranchScope` 開始，方法的參數裡不再有 `branchId`，想忘也忘不了：

```csharp
// 寫法 B：分店條件集中在一個地方，查詢和寫入都從這裡開始
public class BranchScope(Db db, int branchId)
{
    public int BranchId => branchId;

    public IEnumerable<T> Query<T>() where T : class, IBranchOwned =>
        db.Set<T>().Where(x => x.BranchId == branchId);

    public void Add<T>(T entity) where T : class, IBranchOwned
    {
        if (entity.BranchId == 0) entity.BranchId = branchId;   // 沒填就用目前分店
        else if (entity.BranchId != branchId)
            throw new BranchMismatchException(
                $"{typeof(T).Name} 屬於分店 {entity.BranchId}，目前分店是 {branchId}");
        db.Set<T>().Add(entity);
    }
}

public class BranchMismatchException(string message) : Exception(message);

public class AppointmentQueriesB(BranchScope scope)
{
    public List<Appointment> ForDay(DateOnly day) =>
        scope.Query<Appointment>()
             .Where(a => DateOnly.FromDateTime(a.StartAt) == day).ToList();

    public List<Appointment> ReminderList(DateOnly today) =>
        scope.Query<Appointment>()
             .Where(a => DateOnly.FromDateTime(a.StartAt) == today.AddDays(1)).ToList();

    public Appointment Book(int groomerId, string petName, DateTime startAt)
    {
        // 美容師也用同一個 scope 查：查不到，就是別家店的
        var groomer = scope.Query<Groomer>().SingleOrDefault(g => g.Id == groomerId)
            ?? throw new BranchMismatchException($"美容師 {groomerId} 不屬於分店 {scope.BranchId}");
        var a = new Appointment { GroomerId = groomer.Id, PetName = petName, StartAt = startAt };
        scope.Add(a);
        return a;
    }
}
```

三個重點：

- **查詢**：`Query<T>()` 只回傳目前分店的資料，呼叫端拿不到其他分店的列。
- **寫入**：沒填 `BranchId` 就自動帶目前分店，填了別家店就直接丟例外。
- **參照其他資料**：預約要選美容師，美容師也用同一個 scope 查。C 店的畫面送來 A 店美容師的編號，會查不到，預約就建不起來。

同一組資料（A 店明天 5 筆、B 店 4 筆、C 店 2 筆）兩種寫法各跑一次：

```figure caption="實際執行結果：寫法 A 的提醒名單把 A、B 店的 9 筆也算進 C 店；寫法 B 只看得到 C 店自己的，選錯店的美容師或塞別家店的資料都會被擋下" width="820"
<div style="font-family:var(--mono);font-size:13px;line-height:1.7;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere;">
<div style="color:#8FA3AD">$ dotnet run -- queries</div>
<div style="color:#fff;font-weight:700">== 寫法 A：每個查詢自己帶分店條件 ==</div>
<div style="">C 店 10/15 預約（ForDay）：2 筆</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">C 店明日提醒名單（ReminderList）：11 筆</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">&nbsp; 分店 1：5 筆、分店 2：4 筆、分店 3：2 筆</div>
<div style="color:#fff;font-weight:700">== 寫法 B：查詢從 BranchScope 開始 ==</div>
<div style="">C 店 10/15 預約：2 筆</div>
<div style="background:rgba(46,139,87,.32);border-left:3px solid #5FBF8A;margin:0 -12px;padding:0 9px;color:#fff">C 店明日提醒名單：2 筆</div>
<div style="background:rgba(46,139,87,.32);border-left:3px solid #5FBF8A;margin:0 -12px;padding:0 9px;color:#fff">C 店預約，選了 A 店的美容師 1 → 擋下：美容師 1 不屬於分店 3</div>
<div style="background:rgba(46,139,87,.32);border-left:3px solid #5FBF8A;margin:0 -12px;padding:0 9px;color:#fff">C 店程式塞一筆分店 1 的預約 → 擋下：Appointment 屬於分店 1，目前分店是 3</div>
<div style="">C 店預約，選了 C 店的美容師 6 → 成功，BranchId = 3</div>
</div>
```

用 EF Core 的系統，官方文件的「Global Query Filters」就有多租戶的範例：在 `OnModelCreating` 用 `HasQueryFilter(b => b.TenantId == tenantId)` 替實體加上篩選，之後這個 `DbContext` 的 LINQ 查詢都會自動帶條件，`IgnoreQueryFilters()` 可以在單一查詢關掉。要注意的是，用 Dapper 或其他方式直接寫 SQL 的查詢不經過 EF，篩選不會作用；文件也提醒，必要導覽屬性（required navigation）指向有篩選的實體時，可能因為 inner join 少掉資料。以上是官方文件的說明，本文沒有執行 EF Core。

### 找出還在繞過分店範圍的程式

改成 `BranchScope` 之後，要確認沒有程式還直接碰資料表。示範專案裡，直接存取資料的寫法是 `.Set<`，排除資料存取本身、`BranchScope` 和測試資料三個檔案，剩下的就是要檢查的地方：

```text
$ grep -n "\.Set<" *.cs | grep -v -e "^Db.cs" -e "^BranchScope.cs" -e "^Seed.cs"
Access.cs:23:        return db.Set<T>().ToList();
QueriesA.cs:6:        db.Set<Appointment>()
QueriesA.cs:12:        db.Set<Appointment>()
```

`QueriesA.cs` 是舊寫法，要改掉。`Access.cs:23` 是刻意留的：跨店報表的入口，下面「權限」一節會說明它怎麼被限制。實際的專案要依使用的資料存取方式調整搜尋字串，例如直接寫 SQL 的系統，可以搜尋分店資料表的名稱，再逐一確認有沒有帶 `branch_id`。

## 資料庫也擋一層：外鍵把 branch_id 一起比對

程式擋住了，資料庫最好也擋一層，因為有些寫入根本不經過這支程式：批次匯入、管理工具手動改資料、以後別人寫的程式。

預約表只對美容師編號設外鍵，資料庫只會確認「有這位美容師」，不會確認「這位美容師在這家店」。把外鍵改成同時比對 `branch_id` 和 `groomer_id`，C 店的預約就參照不到 A 店的美容師：

```sql
CREATE TABLE groomers (
  id        INT AUTO_INCREMENT PRIMARY KEY,
  branch_id INT NOT NULL,
  name      VARCHAR(50) NOT NULL,
  UNIQUE KEY uq_groomer_branch (branch_id, id),          -- 給複合外鍵參照用
  CONSTRAINT fk_groomer_branch FOREIGN KEY (branch_id) REFERENCES branches (id)
);

CREATE TABLE appointments (
  id          INT AUTO_INCREMENT PRIMARY KEY,
  branch_id   INT NOT NULL,
  groomer_id  INT NOT NULL,
  customer_id INT NOT NULL,
  pet_name    VARCHAR(50) NOT NULL,
  start_at    DATETIME NOT NULL,
  KEY ix_appt_branch_start (branch_id, start_at),
  -- 預約和美容師必須是同一家店：外鍵同時比對 branch_id 和 groomer_id
  CONSTRAINT fk_appt_groomer_same_branch
    FOREIGN KEY (branch_id, groomer_id) REFERENCES groomers (branch_id, id),
  CONSTRAINT fk_appt_customer FOREIGN KEY (customer_id) REFERENCES customers (id)
);
```

被參照的 `groomers` 要先有 `(branch_id, id)` 的唯一鍵，外鍵才建得起來。`id` 本身已經是主鍵，這個唯一鍵不會多擋什麼，只是讓外鍵有對象可以參照。另外，分店資料幾乎每個查詢都帶 `branch_id`，索引也從 `branch_id` 開頭，例如上面的 `ix_appt_branch_start`。

```figure caption="實際執行結果（MariaDB 10.11）：C 店的預約選了 A 店的美容師，被外鍵 fk_appt_groomer_same_branch 擋下；改選 C 店的美容師 6 才寫得進去" width="820"
<div style="font-family:var(--mono);font-size:13px;line-height:1.7;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere;">
<div style="color:#8FA3AD">$ mariadb -t --force petshop &lt; fk.sql</div>
<div style="">INSERT INTO appointments (branch_id, groomer_id, customer_id, pet_name, start_at)</div>
<div style="">VALUES (3, 1, 1, &#x27;豆豆&#x27;, &#x27;2026-10-16 14:00&#x27;)</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">ERROR 1452 (23000) at line 2: Cannot add or update a child row: a foreign key constraint fails (`petshop`.`appointments`, CONSTRAINT `fk_appt_groomer_same_branch` FOREIGN KEY (`branch_id`, `groomer_id`) REFERENCES `groomers` (`branch_id`, `id`))</div>
<div style="">+----+-----------+------------+----------+</div>
<div style="">| id | branch_id | groomer_id | pet_name |</div>
<div style="">+----+-----------+------------+----------+</div>
<div style="">|&nbsp; 2 |&nbsp; &nbsp; &nbsp; &nbsp;  3 |&nbsp; &nbsp; &nbsp; &nbsp; &nbsp; 6 | 豆豆&nbsp;  |</div>
<div style="">+----+-----------+------------+----------+</div>
</div>
```

## 設定值：把 if (branchId == 2) 換成設定表

原本的規則長這樣。開 B 店時只需要區分「B 店」和「其他」，C 店開幕，自然落進「其他」，拿到的是 A 店的規則：

```csharp
// 舊寫法：第二家店開幕時加的判斷
public static class LegacyRules
{
    public static int MaxDaysAhead(int branchId) => branchId == 2 ? 14 : 30;
    public static string CloseTime(int branchId) => branchId == 2 ? "21:00" : "20:00";
    public static bool CatGrooming(int branchId) => true;
}
```

改成三層：程式裡的預設值、連鎖預設、分店設定，分店只存和預設不一樣的值。設定鍵也集中定義，每個鍵附上檢查規則：

```csharp
// 設定鍵集中定義：名稱、預設值、怎麼檢查
public record SettingDef(string Key, string Default, Func<string, bool> IsValid, string Rule);

public static class SettingDefs
{
    public static readonly SettingDef[] All =
    {
        new("booking.max_days_ahead", "30",
            v => int.TryParse(v, out var n) && n is >= 1 and <= 90, "1～90 的整數"),
        new("store.close_time", "20:00",
            v => TimeOnly.TryParseExact(v, "HH:mm", out _), "HH:mm，半形冒號"),
        new("feature.cat_grooming", "on",
            v => v is "on" or "off", "on 或 off"),
    };

    public static SettingDef? Find(string key) => All.FirstOrDefault(d => d.Key == key);
}

// 從設定表讀進來的一列：BranchId 為 null 是全連鎖預設
public record SettingRow(int? BranchId, string Key, string Value);

public class BranchSettings(List<SettingRow> rows)
{
    public (string Value, string Source) Get(int branchId, string key)
    {
        var def = SettingDefs.Find(key) ?? throw new KeyNotFoundException(key);
        var own = rows.FirstOrDefault(r => r.BranchId == branchId && r.Key == key);
        if (own != null) return (own.Value, "分店設定");
        var chain = rows.FirstOrDefault(r => r.BranchId == null && r.Key == key);
        if (chain != null) return (chain.Value, "連鎖預設");
        return (def.Default, "程式預設");
    }

    // 啟動時檢查：打錯的鍵、格式不對的值，不要等到客人訂位才發現
    public List<string> Validate()
    {
        var errors = new List<string>();
        foreach (var r in rows)
        {
            var where = r.BranchId is int b ? $"分店 {b}" : "連鎖預設";
            var def = SettingDefs.Find(r.Key);
            if (def == null)
                errors.Add($"{where}：{r.Key} 不是已定義的設定鍵");
            else if (!def.IsValid(r.Value))
                errors.Add($"{where}：{r.Key} = \"{r.Value}\" 不合規則（{def.Rule}）");
        }
        return errors;
    }
}
```

`Validate()` 要在程式啟動時跑，這步很重要。C 店第一版設定是人工輸入的，三個值都打錯：鍵名少了一個 s、冒號是全形、開關寫成中文「關」。沒有檢查的話，`Get` 找不到 `booking.max_days_ahead` 就會安靜地用程式預設 30 天，打烊時間解析失敗的處理則看當初怎麼寫，結果又回到開頭那三個症狀：

```figure caption="實際執行結果：第一版設定的三個錯字在啟動時就被列出來；修正後，C 店三個值都來自分店設定，舊寫法在 C 店三個都錯" width="1000"
<div style="font-family:var(--mono);font-size:13px;line-height:1.7;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere;">
<div style="color:#8FA3AD">$ dotnet run -- settings</div>
<div style="color:#fff;font-weight:700">== C 店上線前的第一版設定：啟動檢查 ==</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">&nbsp; 分店 3：booking.max_day_ahead 不是已定義的設定鍵</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">&nbsp; 分店 3：store.close_time = &quot;19：00&quot; 不合規則（HH:mm，半形冒號）</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">&nbsp; 分店 3：feature.cat_grooming = &quot;關&quot; 不合規則（on 或 off）</div>
<div style="color:#fff;font-weight:700">== 修正後：每家店實際生效的值 ==</div>
<div style="">&nbsp; 啟動檢查：0 個錯誤</div>
<div style="">&nbsp; 分店 1：booking.max_days_ahead=30（程式預設）&nbsp; store.close_time=20:00（程式預設）&nbsp; feature.cat_grooming=on（程式預設）</div>
<div style="">&nbsp; &nbsp; 舊寫法：booking.max_days_ahead=30&nbsp; store.close_time=20:00&nbsp; feature.cat_grooming=on</div>
<div style="">&nbsp; 分店 2：booking.max_days_ahead=14（分店設定）&nbsp; store.close_time=21:00（分店設定）&nbsp; feature.cat_grooming=on（程式預設）</div>
<div style="">&nbsp; &nbsp; 舊寫法：booking.max_days_ahead=14&nbsp; store.close_time=21:00&nbsp; feature.cat_grooming=on</div>
<div style="background:rgba(46,139,87,.32);border-left:3px solid #5FBF8A;margin:0 -12px;padding:0 9px;color:#fff">&nbsp; 分店 3：booking.max_days_ahead=21（分店設定）&nbsp; store.close_time=19:00（分店設定）&nbsp; feature.cat_grooming=off（分店設定）</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">&nbsp; &nbsp; 舊寫法：booking.max_days_ahead=30&nbsp; store.close_time=20:00&nbsp; feature.cat_grooming=on</div>
</div>
```

「舊寫法」那一行是同一支程式裡 `LegacyRules` 的結果。搬到設定表時，先讓新舊兩邊對每一家店都算一次、並排比對：A、B 店應該完全一樣（搬移沒有改到既有行為），只有 C 店不同（C 店本來就該有自己的值）。

### 設定表的 NULL 陷阱

直覺的設計是一張表放全部：`branch_id` 為 NULL 代表連鎖預設，再加一個 `(branch_id, setting_key)` 的唯一鍵防止重複。問題是 MySQL 和 MariaDB 的唯一鍵允許多個 NULL：

```text
INSERT INTO branch_settings_v1 VALUES (2, 'store.close_time', '22:00')
ERROR 1062 (23000) at line 11: Duplicate entry '2-store.close_time' for key 'uq_setting'
+-----------+------------------+---------------+
| branch_id | setting_key      | setting_value |
+-----------+------------------+---------------+
|      NULL | store.close_time | 20:00         |
|      NULL | store.close_time | 21:00         |
|         2 | store.close_time | 21:00         |
+-----------+------------------+---------------+
```

分店 2 的第二筆被擋下了，連鎖預設的兩筆 `store.close_time` 卻都寫進去了。之後程式讀到哪一筆，要看查詢的順序。示範改成兩張表：`setting_defaults`（連鎖預設，主鍵是 `setting_key`）和 `branch_settings`（主鍵是 `branch_id, setting_key`），兩邊的唯一鍵都沒有 NULL，讀進程式時再合在一起。SQL Server 的唯一索引只允許一個 NULL，行為不同，但拆成兩張表在兩種資料庫都一樣清楚。

## 權限：分店編號從登入來，每個請求都重查

隔開資料的前提是「現在是哪一家店」這個值可信。常見的漏洞是直接拿網址或表單帶來的 `branch=2` 建立分店範圍，B 店店員把網址改成 `branch=1`，就看到 A 店的資料了。

```csharp
// user_branch_roles 表的一列：誰在哪一家店、是什麼角色
public record UserBranchRole(string UserId, int BranchId, string Role);

// hqUsers：總部人員另外一張表，可以開任何一家店
public class BranchAccess(List<UserBranchRole> roles, HashSet<string> hqUsers)
{
    // 每個請求都重查一次；分店編號來自登入後選的分店，網址或表單帶來的值只當「想切換到哪」
    public BranchScope? Open(Db db, string userId, int branchId)
    {
        var allowed = hqUsers.Contains(userId) ||
            roles.Any(r => r.UserId == userId && r.BranchId == branchId);
        return allowed ? new BranchScope(db, branchId) : null;
    }

    // 跨店報表另開一個入口：只有總部角色能用，而且每次都留紀錄
    public List<T> AcrossBranches<T>(Db db, string userId, string reason, List<string> audit)
        where T : class, IBranchOwned
    {
        if (!hqUsers.Contains(userId))
            throw new UnauthorizedAccessException($"{userId} 不是總部角色");
        audit.Add($"{userId} 跨店查詢 {typeof(T).Name}，原因：{reason}");
        return db.Set<T>().ToList();
    }
}
```

`user_branch_roles` 記錄每個人在哪幾家店、是什麼角色；區經理負責兩家店，就有兩列。總部人員另外放在 `hq_users` 表。每個請求都重查一次，不只在登入時查：店員調店、離職，拿掉那一列之後，下一個請求就開不了。

```figure caption="實際執行結果：改網址換不了分店；區經理只能開自己負責的店；跨店查詢只有總部人員能用，而且留下原因" width="760"
<div style="font-family:var(--mono);font-size:13px;line-height:1.7;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere;">
<div style="color:#8FA3AD">$ dotnet run -- access</div>
<div style="">u_b01（B 店店員）開 B 店 → 可以，今日預約 3 筆</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">u_b01 把網址的 branch=2 改成 1 → 拒絕</div>
<div style="">u_m01（區經理，A、B 店）開 A 店 → 可以，今日預約 4 筆</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">u_m01 開 C 店 → 拒絕</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">u_b01 跨店查詢預約 → 擋下：u_b01 不是總部角色</div>
<div style="background:rgba(46,139,87,.32);border-left:3px solid #5FBF8A;margin:0 -12px;padding:0 9px;color:#fff">owner 跨店查詢預約 → 18 筆</div>
<div style="color:#8FA3AD">&nbsp; 紀錄：owner 跨店查詢 Appointment，原因：10 月營業報表</div>
</div>
```

跨店的需求一定會有，例如老闆要看全部分店的月營業額。與其讓 `BranchScope` 多一個「不篩選」的選項，不如另開一個入口：只有總部人員能用、每次都要填原因、都留紀錄。這樣用 grep 搜尋的時候，跨店存取只會出現在這一個地方。

```mermaid caption="每個請求怎麼決定「現在是哪一家店」：分店編號從登入後的選擇來，每次都重查權限，跨店另走一個入口"
flowchart TD
  A[請求進來] --> B{要跨店資料？}
  B -- 是 --> C{總部人員？}
  C -- 否 --> X1[拒絕]
  C -- 是 --> D[AcrossBranches<br/>寫下誰、為什麼查]
  B -- 否 --> E[取登入後選的分店<br/>網址帶的 branch 只當「想切換到哪」]
  E --> F{user_branch_roles<br/>有這家店？}
  F -- 否 --> X2[拒絕]
  F -- 是 --> G[建立 BranchScope]
  G --> H[查詢與寫入<br/>都從 scope 開始]
```

## 隔離測試：新加一張表，測試會先發現

`BranchScope` 只保護有實作 `IBranchOwned` 的類別。C 店上線前加了簡訊紀錄 `SmsLog`，資料表有 `branch_id`，類別也有 `BranchId` 屬性，卻忘了實作介面，所以它根本不會經過 `BranchScope`，查詢的人只能直接存取資料表：

```csharp
// 屬於某一家分店的資料，一律實作這個介面
public interface IBranchOwned { int BranchId { get; set; } }
// …（Groomer、Appointment 略）

// 後來加的簡訊紀錄：有 BranchId 欄位，卻忘了實作 IBranchOwned
public class SmsLog
{
    public int Id { get; set; }
    public int BranchId { get; set; }
    public string Phone { get; set; } = "";
    public string Body { get; set; } = "";
}
```

這種遺漏不用靠人記得檢查，寫成測試：用反射找出所有有 `BranchId` 屬性的資料類別，確認都實作了介面；再對每一種分店資料，各在兩家店放一筆，確認分店 2 查不到、也寫不進分店 1 的資料。新的資料類別只要實作介面，就自動多一項測試，不用另外寫。

```csharp
// 隔離測試：不用測試框架，直接跑、印出 PASS／FAIL
public static class IsolationTests
{
    public static int Run(Type[] allTypes)
    {
        // 只看資料表對應的類別（放在 Entities 命名空間），設定、權限這些類別不算
        var types = allTypes.Where(t => t.Namespace == "Entities").ToArray();
        var failed = 0;
        void Check(string name, Func<string?> test)
        {
            var error = test();
            Console.WriteLine(error == null ? $"PASS  {name}" : $"FAIL  {name}\n      {error}");
            if (error != null) failed++;
        }

        // 1. 有 BranchId 欄位的類別都要實作 IBranchOwned，才會走 BranchScope
        Check("有 BranchId 欄位的類別都實作 IBranchOwned", () =>
        {
            var missing = types
                .Where(t => t.GetProperty("BranchId") != null && !typeof(IBranchOwned).IsAssignableFrom(t))
                .Select(t => t.Name).ToList();
            return missing.Count == 0 ? null : "沒有實作：" + string.Join("、", missing);
        });

        // 2. 每一種分店資料：分店 2 查不到分店 1 的，也寫不進分店 1 的
        var owned = types.Where(t => t.IsClass && typeof(IBranchOwned).IsAssignableFrom(t));
        foreach (var t in owned.OrderBy(t => t.Name))
            Check($"{t.Name}：分店 2 查不到、也寫不進分店 1 的資料", () =>
                (string?)typeof(IsolationTests).GetMethod(nameof(CannotSeeOrWriteOther))!
                    .MakeGenericMethod(t).Invoke(null, null));

        return failed;
    }

    public static string? CannotSeeOrWriteOther<T>() where T : class, IBranchOwned, new()
    {
        var db = new Db();
        new BranchScope(db, 1).Add(new T());
        new BranchScope(db, 2).Add(new T());

        var seen = new BranchScope(db, 2).Query<T>().Select(x => x.BranchId).ToList();
        if (seen.Any(b => b != 2)) return "看得到其他分店的資料";

        try
        {
            new BranchScope(db, 2).Add(new T { BranchId = 1 });
            return "寫入分店 1 的資料沒有被擋下";
        }
        catch (BranchMismatchException) { return null; }
    }
}
```

第一版測試掃描了整個組件，把 `UserBranchRole`、`SettingRow` 這些有 `BranchId` 屬性、卻不是資料表的類別也抓了進來。所以示範把資料類別放進 `Entities` 命名空間，測試只看這個範圍。用 EF Core 的系統，可以改成從 `DbContext` 的模型取得實體清單（`Model.GetEntityTypes()`），這部分本文沒有執行。

```figure caption="實際執行結果：修正前，隔離測試抓到有 BranchId 卻沒實作 IBranchOwned 的 SmsLog；補上介面後，SmsLog 自動多一項測試並通過" width="760"
<div style="font-family:var(--mono);font-size:13px;line-height:1.7;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere;">
<div style="color:#8FA3AD">$ dotnet run -- tests&nbsp; &nbsp; &nbsp; &nbsp; # 修正前</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">FAIL&nbsp; 有 BranchId 欄位的類別都實作 IBranchOwned</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">&nbsp; &nbsp; &nbsp; 沒有實作：SmsLog</div>
<div style="">PASS&nbsp; Appointment：分店 2 查不到、也寫不進分店 1 的資料</div>
<div style="">PASS&nbsp; Groomer：分店 2 查不到、也寫不進分店 1 的資料</div>
<div style="color:#fff;font-weight:700">1 項失敗</div>
<div style="margin-top:14px;color:#8FA3AD">$ dotnet run -- tests&nbsp; &nbsp; &nbsp; &nbsp; # SmsLog 補上 IBranchOwned 之後</div>
<div style="">PASS&nbsp; 有 BranchId 欄位的類別都實作 IBranchOwned</div>
<div style="">PASS&nbsp; Appointment：分店 2 查不到、也寫不進分店 1 的資料</div>
<div style="">PASS&nbsp; Groomer：分店 2 查不到、也寫不進分店 1 的資料</div>
<div style="background:rgba(46,139,87,.32);border-left:3px solid #5FBF8A;margin:0 -12px;padding:0 9px;color:#fff">PASS&nbsp; SmsLog：分店 2 查不到、也寫不進分店 1 的資料</div>
<div style="color:#fff;font-weight:700">全部通過</div>
</div>
```

資料庫這一側，用同一個規則掃描：每張表要嘛有 `branch_id`，要嘛在資料表註解寫明 `scope=shared`。兩者都沒有的，代表還沒有人決定它屬於哪一類：

```sql
-- 每張表要嘛有 branch_id，要嘛在註解寫明 scope=shared；兩者都沒有的列出來
SELECT t.TABLE_NAME AS table_name,
       CASE WHEN SUM(c.COLUMN_NAME = 'branch_id') > 0 THEN 'branch'
            WHEN t.TABLE_COMMENT LIKE '%scope=shared%' THEN 'shared'
            ELSE '>> 未標示' END AS scope
FROM information_schema.TABLES t
JOIN information_schema.COLUMNS c
  ON c.TABLE_SCHEMA = t.TABLE_SCHEMA AND c.TABLE_NAME = t.TABLE_NAME
WHERE t.TABLE_SCHEMA = 'petshop' AND t.TABLE_TYPE = 'BASE TABLE'
GROUP BY t.TABLE_NAME, t.TABLE_COMMENT
ORDER BY scope, table_name;
```

```figure caption="實際執行結果（MariaDB 10.11）：候補名單 waitlist_entries 沒有 branch_id，也沒標示共用，被列在最上面（mariadb 用字元數對齊，中文那一列的框線會歪）" width="620"
<div style="font-family:var(--mono);font-size:13px;line-height:1.7;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;white-space:pre;"><div style="color:#8FA3AD">$ mariadb -t petshop &lt; scan.sql</div><div style="">+-------------------+--------------+</div><div style="">| table_name        | scope        |</div><div style="">+-------------------+--------------+</div><div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">| waitlist_entries  | &gt;&gt; 未標示 |</div><div style="">| appointments      | branch       |</div><div style="">| branch_settings   | branch       |</div><div style="">| groomers          | branch       |</div><div style="">| sms_logs          | branch       |</div><div style="">| user_branch_roles | branch       |</div><div style="">| branches          | shared       |</div><div style="">| customers         | shared       |</div><div style="">| hq_users          | shared       |</div><div style="">| setting_defaults  | shared       |</div><div style="">+-------------------+--------------+</div></div>
```

候補名單被列出來了。客人排的是「C 店 10 月 20 日的候補」，它屬於分店資料，要補上 `branch_id`。這支查詢和上面的隔離測試一樣，可以放進每次部署前的檢查，新表忘了標示就不能上線。

## 新增一家分店：只寫資料，不改程式

上面都做完之後，新增一家店就全部是資料：`branches` 一列、和預設不同的設定、美容師、店員帳號與權限。示範用同一支程式新增 D 店，沒有改任何一行程式：

```figure caption="實際執行結果：D 店只新增資料，沒有改任何一行程式；設定、權限、跨店擋下都照規則運作" width="1000"
<div style="font-family:var(--mono);font-size:13px;line-height:1.7;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere;">
<div style="color:#8FA3AD">$ dotnet run -- newbranch</div>
<div style="color:#fff;font-weight:700">新增分店 4（D 店）：branch_settings 2 列、groomers 2 列、user_branch_roles 2 列</div>
<div style="background:rgba(46,139,87,.32);border-left:3px solid #5FBF8A;margin:0 -12px;padding:0 9px;color:#fff">&nbsp; 啟動檢查：0 個錯誤</div>
<div style="">&nbsp; 分店 4：booking.max_days_ahead=30（程式預設）&nbsp; store.close_time=19:30（分店設定）&nbsp; feature.cat_grooming=off（分店設定）</div>
<div style="">&nbsp; u_d01 開分店 4 → 可以</div>
<div style="">&nbsp; u_d01 開分店 3 → 拒絕</div>
<div style="">&nbsp; u_m01 開分店 4 → 可以</div>
<div style="background:rgba(46,139,87,.32);border-left:3px solid #5FBF8A;margin:0 -12px;padding:0 9px;color:#fff">&nbsp; D 店預約，選了 C 店的美容師 6 → 擋下：美容師 6 不屬於分店 4</div>
<div style="">&nbsp; D 店預約，選了 D 店的美容師 7 → 成功，BranchId = 4</div>
</div>
```

D 店沒有設定 `booking.max_days_ahead`，自動用程式預設的 30 天；打烊時間和貓咪美容是 D 店自己的值。店員 `u_d01` 只開得了 D 店，負責 D 店的區經理 `u_m01` 多了一列權限就開得了。

```mermaid caption="新增一家分店的步驟：全部是資料，最後用同一組檢查確認"
flowchart TD
  A[branches 新增一列] --> B[branch_settings<br/>只寫和預設不一樣的值]
  B --> C[美容師、店員帳號<br/>user_branch_roles]
  C --> D[啟動檢查<br/>設定鍵與格式]
  D --> E[隔離測試<br/>資料表範圍掃描]
  E --> F{都通過？}
  F -- 否 --> G[修資料或補程式<br/>再跑一次]
  G --> D
  F -- 是 --> H[用新分店帳號<br/>實際走一次預約]
```

最後一步「用新分店帳號實際走一次預約」不能省。設定和權限都是人工輸入的資料，啟動檢查只能確認格式對，確認不了「19:30 是不是 D 店真正的打烊時間」。

## 已經上線的系統，照這個順序改

開頭那套系統已經有兩家店在用，不可能停下來重寫。比較穩的順序是：

1. **盤點**：用 grep 找出所有 `branchId ==` 的判斷，和所有直接存取分店資料表的地方；用上面的掃描查詢列出每張表的類型。
2. **先補測試**：隔離測試和設定的新舊對照先寫好，之後每一步改完都跑一次。
3. **查詢搬進分店範圍**：一次搬一個功能，從會被店員直接看到的列表和名單開始。
4. **規則搬進設定表**：新舊並排比對，A、B 店結果完全一樣才切換。
5. **資料庫補外鍵與標示**：補外鍵之前，先查有沒有已經跨店參照的舊資料，有的話先修資料，否則外鍵建不起來。

## 學到什麼

- **先把每張表分類。** 分店資料、全連鎖共用、共用但分店可不同；會員要不要共用，先問老闆。
- **分店條件集中在一個地方。** 查詢和寫入都從分店範圍開始，方法參數裡不要有 `branchId`；參照其他資料時也走同一個範圍。
- **資料庫也擋一層。** 分店資料之間的外鍵把 `branch_id` 一起比對，批次和手動改資料也繞不過去。
- **規則放設定表，不放 if。** 設定鍵集中定義、啟動時檢查；唯一鍵裡別放會是 NULL 的欄位。
- **分店編號從登入來，每個請求都重查。** 網址和表單帶來的值只當「想切換到哪」；跨店存取另開一個會留紀錄的入口。
- **隔離測試會隨著新資料表自動變多。** 忘了標示的類別和資料表，在上線前就被抓出來。

如果你的系統正要從一家店擴到多家店，或已經出現「看到別家店的資料」「開新店要改程式」這類狀況，問達工作室可以先盤點哪些查詢和資料表沒有分店條件、哪些規則寫死在程式裡，再把分店範圍、設定表和隔離測試補上。

> 本文的 C# 示範程式在 Ubuntu 24.04 沙盒（.NET SDK 8.0.134）實際執行，資料放在記憶體的 `List` 代替資料表。文中的程式碼與執行時相同，只省略了每個檔案開頭的 `using Entities;`（`Models.cs` 開頭是 `namespace Entities;`），以及 `Models.cs` 的 `Groomer`、`Appointment`、`Customer` 類別；產生示範資料的 `Seed.cs` 與執行各情境的 `Program.cs` 沒有列出。圖中的輸出為實際輸出。「修正前」的測試結果，是把 `SmsLog` 的介面暫時拿掉後，用同一份程式執行的結果。SQL 在同一沙盒的 MariaDB 10.11.14 實際執行。EF Core 的 `HasQueryFilter`、`IgnoreQueryFilters()`、必要導覽屬性的提醒與 `Model.GetEntityTypes()`，取自 EF Core 官方文件，沒有在本文環境執行；MySQL 唯一鍵允許多個 NULL 取自 MySQL 官方文件、SQL Server 唯一索引只允許一個 NULL，兩者都沒有在本文環境執行。
