# fnOS 应用签名与开发者证书参考

用途：为提交应用中心或开发者中心的 `.fpk` 配置开发者证书并完成签名。

官方来源：

- https://developer.fnnas.com/docs/quick-started/app-signing/
- https://developer.fnnas.com/docs/cli/fnpack/

资料快照日期：2026-12-06。

## 1. 适用范围

- 首次上架和版本更新提交的 `.fpk` 必须使用当前开发者的有效证书签名。
- 本地调试可用 `fnpack build --nosign` 跳过签名；这类包不能提交上架。
- 支持签名校验的系统在手动安装时会联网校验签名证书，提示与排查见第 7 节。
- `fnpack` V1.3.3 起支持打包时签名；当前官方文档版本为 V1.3.4。更早版本不一定支持 `cert` 与 `--key/--cert`，以帮助信息为准。

## 2. 准备工具与账号

需要：

- OpenSSL。
- 支持 `cert` 和签名打包的 `fnpack`。
- 开发者中心账号：提交申请，审核通过后通过邮件激活。

确认当前工具是否支持签名：

```bash
openssl version
fnpack cert --help
fnpack build --help
```

命令不支持时，先获取支持签名的 `fnpack` 版本，不要假设旧版本可用。

## 3. 生成私钥与 CSR

在专门保存签名材料的独立目录中执行，不要放在应用项目目录里：

```bash
openssl req -new -newkey rsa:2048 -nodes -keyout developer.key -out developer.csr \
  -subj "/CN=fnOS Development/O=fnOS/OU=P1"
```

- 该命令一次生成 RSA 私钥 `developer.key` 和证书请求 `developer.csr`。
- `-subj` 已指定请求信息，不会再逐项询问；最终证书中的开发者身份由平台签发时写入。
- `-nodes` 生成不带口令加密的私钥，需限制文件权限并妥善备份。

Linux 和 macOS 可进一步限制私钥权限：

```bash
chmod 600 developer.key
```

私钥必须：

- 只保存在本地。
- 只上传 `developer.csr`，不上传 `developer.key`。
- 不放进应用项目、代码仓库或 `.fpk` 包。

已有签名材料时，使用新目录生成，避免覆盖原私钥。

## 4. 申请并下载证书

1. 登录开发者中心，进入开发者证书管理页面。
2. 上传 `developer.csr`，由平台签发应用签名证书。
3. 签发成功后下载证书，以下示例使用文件名 `developer.crt`。

- 一个开发者同时最多拥有一张有效证书。
- 下载的证书不包含私钥，必须与生成 CSR 时使用的私钥配套。

## 5. 导入并检查证书

在签名材料所在目录执行：

```bash
fnpack cert import -key ./developer.key -crt ./developer.crt
fnpack cert status
```

- 导入时会在本地检查文件、私钥和证书格式、公钥是否匹配，以及证书用途和有效期。
- `fnpack cert status` 可查看本地证书状态、有效期和文件位置。
- 同一私钥对应的新证书可仅更新证书文件：`fnpack cert import -crt ./developer.crt`
- 重新签发时如果生成了新私钥，必须同时导入新的私钥和证书。
- 本地导入不做联网校验：导入成功不代表证书一定未注销，也不代表该证书属于当前上传账号或应用包名的所有者；上传和安装时仍会进行相应校验。

## 6. 签名打包

进入应用项目目录，使用已导入的证书打包：

```bash
fnpack build
```

也可以显式指定签名文件路径：

```bash
fnpack build --key /path/to/developer.key --cert /path/to/developer.crt
```

- `fnpack` 自动生成包内的 `META-INF/signature.json`、`META-INF/checksums.json` 和 `META-INF/developer.crt`，无需手工创建或修改。
- 修改应用内容后，应重新打包签名。
- 仅用于本地调试的无签名包：`fnpack build --nosign`

## 7. 安装与上传时的签名问题

应用中心手动安装会联网校验签名证书，不同系统版本的界面可能不同：

| 提示 | 排查方向 |
| --- | --- |
| 未经验证应用安全提示 | 应用包缺少可信签名，例如本地使用 `--nosign` 打包 |
| 安装文件校验失败 | 签名证书是否有效、是否已注销，以及证书所有者与应用归属是否一致 |
| 无法校验安装文件 | 设备网络及校验服务连接，恢复后重试 |

上传与审核阶段：

- 缺少可信签名、证书无效或已注销、签名证书不属于当前开发者时，安装包处理会失败，不能进入审核。
- 上传提示签名证书不一致时，核对登录的开发者账号、签名证书和应用归属。
- 本节提示针对应用中心手动安装；`appcenter-cli` 不提供相同的确认交互。

## 8. 注销与重新签发

- 私钥泄露或不再使用证书时，在开发者中心注销证书。
- 注销后该证书不能用于新版本上架，手动安装时可能无法通过安全校验；已经发布的商店版本不受影响。
- 重新签发时，在新目录生成新的私钥和 CSR，不要复用已泄露或已注销证书对应的私钥；下载新证书后同时导入新私钥和证书，再重新打包。

## 9. 常见问题

| 情况 | 处理方式 |
| --- | --- |
| macOS 提示 fnpack 无法打开，或终端显示 `killed` | 按 fnpack 文档的 macOS 首次运行指引检查系统拦截；`killed` 也可能有其他原因 |
| 证书或私钥未配置 | 首次导入时同时指定 `-key` 和 `-crt` |
| 证书与私钥不匹配 | 使用生成该 CSR 的私钥及对应签发证书，不要混用不同批次文件 |
| 证书已过期或已注销 | 在开发者中心处理证书后重新打包，不要继续使用旧包提交 |
| 上传提示签名证书不一致 | 核对登录开发者账号、签名证书和应用归属 |

## 10. 输出与审查清单

给出签名方案时说明：

- 签名材料目录与私钥权限（不要输出私钥内容）。
- 证书来源与签发账号。
- 打包命令：正式包不带 `--nosign`。
- 验收：`fnpack cert status` 状态正常，安装签名包，上传前确认未使用 `--nosign`。

审查时禁止：

- 私钥进入仓库、应用项目、`.fpk` 或日志。
- 上传 `developer.key`。
- 使用 `--nosign` 生成的包提交上架。
- 复用已泄露或已注销证书对应的私钥。

## 官方来源

- https://developer.fnnas.com/docs/quick-started/app-signing/
- https://developer.fnnas.com/docs/quick-started/test-application/
- https://developer.fnnas.com/docs/quick-started/publish-application/
- https://developer.fnnas.com/docs/cli/fnpack/
