# 和「电脑 DS」配合部署静态站（121.36.102.173 / C:\junge-astock）

## 分工

| 谁 | 手上有什么 | 只负责 |
|---|---|---|
| **电脑 DS**（你 PC 上的 AI） | `D:\AI\junge-astock` 源文件、`D:\AI\deploy\deploy_static_site.py`、能跑 PowerShell + WinRM | 采集清单、备份、上传覆盖、回传 hash |
| **我**（沙箱） | 能访问 `http://121.36.102.173/`、能读你贴过来的文本 | 静态文件审查、部署后验证、失败诊断、决定是否回滚 |

关键：**电脑 DS 不要自己判断"要传哪些文件"**，让它先把清单交给我，我出覆盖名单，避免
「传了新 index.html 但缺了它引用的 data.json → 白屏」这类事故。

---

## 第 0 步　电脑 DS 只采集（不上传、不修改）

### 0.1 本地源目录清单

```powershell
$src='D:\AI\junge-astock'
Get-ChildItem $src -Recurse -File |
  Where-Object { $_.Extension -in '.html','.js','.css','.json','.svg','.png','.ico','.txt','.webmanifest' } |
  ForEach-Object {
    "{0}`t{1}`t{2}" -f $_.FullName.Replace($src,''), $_.Length,
      (Get-FileHash $_.FullName -Algorithm SHA256).Hash.Substring(0,16)
  }
```

### 0.2 线上目录清单（经 WinRM 执行，不改任何文件）

```powershell
Get-ChildItem C:\junge-astock -File -Recurse | ForEach-Object {
  "{0}`t{1}`t{2}" -f $_.FullName, $_.Length,
    (Get-FileHash $_.FullName -Algorithm SHA256).Hash.Substring(0,16)
}
```

### 0.3 把两份输出原样贴给我

我会回你一份**精确的覆盖名单**（哪些改、哪些不动、哪些是服务器独有不能删），以及需要补的文件。

---

## 第 1 步　备份 + 覆盖（电脑 DS 执行，我确认名单后再动）

### 1.1 备份（**必须存到 C:\backup，不能存进 C:\junge-astock 自己**）

```powershell
New-Item -ItemType Directory -Force C:\backup | Out-Null
$ts = Get-Date -Format 'yyyyMMdd-HHmm'
Compress-Archive -Path C:\junge-astock\* -DestinationPath "C:\backup\junge-astock-$ts.zip" -Force
Get-Item "C:\backup\junge-astock-$ts.zip" | Select-Object FullName,Length
```

### 1.2 覆盖（只覆盖名单里的文件）

```powershell
$env:WINRM_PWD='你的Administrator真实密码'
& 'C:\Users\QIPAI\AppData\Local\Programs\Python\Python312\python.exe' `
  'D:\AI\deploy\deploy_static_site.py' 'D:\AI\junge-astock' 'C:\junge-astock'
```

### 1.3 回传三段输出给我
1. 备份 zip 路径与大小
2. 部署脚本的完整输出（含错误）
3. 部署后线上清单（重跑 0.2）

---

## 第 2 步　我来验证（不需要你操作）

我在这边会做：
- `GET /` → 200 + `index.html` 的 sha 是否变化
- 标题是否为「实时选股看板」前缀（线上现在是 `实时选股看板 · 2026-12-30 收盘基准`）
- 从 HTML 里抽出**所有** `src` / `href` / `fetch(...)` 路径，逐个请求，全部 200 才算通过
- 检查 JS/CSS 里有没有 `D:\`、`localhost`、`127.0.0.1` 这种只在你电脑上有效的地址
- 编码：文件必须 UTF-8（否则中文乱码，Windows 侧容易存成 GBK）

会把结论 + 基线对比表给你。当前基线（部署前）：

| 文件 | size | sha256(前16) |
|---|---|---|
| index.html | 7168 | `c5f74355f2417047` |
| app.js | 30096 | `0090b0dae03ec402` |
| style.css | 7833 | `9dfadc9f32360e76` |
| favicon.svg | 374 | `e8605d45715ef330` |

---

## 第 3 步　失败才回滚（电脑 DS 执行，我确认后）

```powershell
Remove-Item C:\junge-astock\* -Recurse -Force
Expand-Archive -Path "C:\backup\junge-astock-<时间>.zip" -DestinationPath C:\junge-astock -Force
```

---

## 红线（每步都要遵守）

- 只动 `C:\junge-astock`；**不碰 `C:\quant`、8771 端口、服务器口令、IIS/服务配置**
- 不删服务器上独有的文件（`robots.txt`、图片、数据 json 等），只覆盖同名文件
- 备份必须在 `C:\backup`，否则 `Compress-Archive` 会把备份塞进被覆盖目录
- 部署脚本参数顺序 `源目录 目标目录`，跑前用 `-h` 或读脚本头确认
- 密码只在 `$env:WINRM_PWD` 里用，不写进脚本、不发群里

---

## 粘给电脑 DS 的开场话术

```
你要配合另一个 AI 完成一次静态站部署。约束：
1) 你只负责「采集 / 备份 / 上传 / 回传」，不要自行决定覆盖哪些文件
2) 目标只有 C:\junge-astock；严禁碰 C:\quant、8771 端口、服务器密码、IIS 配置
3) 任何删除动作前必须先备份到 C:\backup\junge-astock-<时间>.zip，并把路径回报
4) 每一步把「完整命令 + 原始输出」贴出来，不要概括
5) 部署后不要自己宣布成功，交回另一 AI 做 HTTP 验证

现在执行第 0 步（采集本地与线上文件清单），把两份输出贴出来。
```
