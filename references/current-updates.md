# fnOS 2026-12 文档更新与常见问题参考

> 官方资料快照：2026-12-06。版本敏感内容优先重新读取更新日志、`llms.txt` 与具体来源页。

## 1. 维护与 AI 取证流程

版本、下载地址、上架规则、字段或接口可能变化。回答或修改前：

1. 先看 `https://developer.fnnas.com/docs/update-log`。
2. 用 `https://developer.fnnas.com/llms.txt` 定位相关页面。
3. 需要完整上下文时读取 `https://developer.fnnas.com/llms-full.txt`。
4. 页面提供“复制给 AI”时，保留 Markdown 正文、代码示例和来源 URL。
5. 不假设未公开接口可用；生成结果仍须在真实 fnOS 设备验证权限、生命周期、数据清理和异常路径。

## 2. 2026-12-02 / 12-03 关键变化

- `index.cgi` 方案已移除。静态页面和系统域名访问使用统一网关。
- 飞牛 App `1.36.0+` 的入口可用 `feature.app` 配置 WebUI 容器。
- fnOS `1.2.1200+` 支持 `service_port` 多端口和向导变量。
- fnOS `1.2.1200+` 提供 `TRIM_SYS_TIMEZONE`。
- `fnpack` 1.3.3 引入签名；当前文档版本为 1.3.4。

## 3. `feature.app` WebUI 容器

仅飞牛 App `1.36.0+` 生效；桌面 Web 和旧 App 忽略这些字段，应用必须有默认样式回退。

```json
{
  ".url": {
    "myapp.main": {
      "title": "My App",
      "icon": "images/icon_{0}.png",
      "type": "iframe",
      "protocol": "",
      "gatewayPrefix": "/app/myapp",
      "gatewaySocket": "app.sock",
      "url": "/app/myapp",
      "allUsers": true,
      "feature": {
        "app": {
          "navigationStyle": "custom",
          "navigationBarTextStyle": "white",
          "navigationBarBackgroundColor": "111111",
          "statusBarStyle": "default",
          "backgroundColor": "111111",
          "pageOrientation": "portrait",
          "desktopMode": "auto",
          "hideCopyLink": true
        }
      }
    }
  }
}
```

| 字段 | 可选值 | 默认值 |
| --- | --- | --- |
| `navigationStyle` | `default` / `custom` | `default` |
| `navigationBarTextStyle` | `auto` / `black` / `white` | `auto` |
| `navigationBarBackgroundColor` | `auto` / 六位 `RRGGBB` | `auto` |
| `statusBarStyle` | `default` / `hidden` | `default` |
| `backgroundColor` | `auto` / 六位 `RRGGBB` | `auto` |
| `pageOrientation` | `auto` / `portrait` / `landscape` | `auto` |
| `desktopMode` | `auto` / `true` / `false` | `auto` |
| `hideCopyLink` | `true` / `false` | `false` |

- 颜色不带 `#`。
- `navigationStyle=custom` 隐藏系统标题与后退内容，但保留右上角菜单；应用自行绘制顶栏。
- `pageOrientation` 在平板上固定自适应。
- `desktopMode=true/false` 固定模式并隐藏用户切换项；`auto` 允许切换并记住上次选择。

## 4. 多端口与向导端口

fnOS `1.2.1200+` 支持：

```ini
os_min_version=1.2.1200
service_port=${wizard_http_port},${wizard_https_port}
checkport=true
```

- 多个端口使用英文逗号。
- 启动前检查所有端口；任一冲突都会阻止启动。
- Docker 声明宿主机映射端口，不是容器内部端口，并保持 Compose 映射一致。
- 只走统一网关、没有独立端口的应用可以省略 `service_port`。

## 5. 环境变量

`TRIM_SYS_TIMEZONE` 是 IANA 时区，例如 `Asia/Shanghai`，需要 fnOS `1.2.1200+`。Docker Compose 可直接使用 `${TRIM_SYS_TIMEZONE}`。使用时同步提高 `os_min_version`。

## 6. 平台与架构

- `platform` 不填时默认为 `x86`。
- `x86` 对应 x86_64，`arm` 对应 aarch64，`all` 表示两者。
- `all` 不会把单架构二进制或镜像变成多架构。
- 原生依赖或镜像不能同时支持两种架构时，分别生成 x86/ARM 包。
- 声明 `all` 时必须在两种架构分别安装、运行测试。

## 7. Root、GPU 与 Docker 权限

- `run-as=root` 或长期以 root 运行 Web/后台监听服务的应用不能上架。
- 默认 `run-as=package`；特权准备操作范围要窄，并在接收外部请求前降权。
- GPU 常见组为 `video`、`render`，但应按 `/dev/dri/renderD128` 等真实设备的组与权限选择。
- 驱动和硬件加速库必须与设备匹配。
- Docker 还需把设备传入容器，并给容器内非 root 进程对应组权限；宿主 `join-groups` 不够。
- 不用 `chmod 777` 或特权容器绕过权限。

## 8. 独立端口鉴权

独立端口不接入 NAS 登录态，必须自行鉴权与授权。端口映射或反向代理可能把服务暴露给公网扫描；网关入口受保护不代表同时存在的原始端口也受保护。验证时应直接访问原始端口，确认文件接口和管理接口不能匿名调用。

## 9. 路径校验细则

用户存储接口建议只接受真实 `/vol*` 存储卷下的绝对路径，并同时满足授权范围与当前用户 ACL。

- `startsWith("/vol")` 无效，`/volume-fake/...` 也会通过。
- 按实际文件操作相同的规则只解码一次，拒绝异常或不支持编码，防止校验后再次解码。
- `/vol1/share` 不能授权 `/vol1/share-other`，必须按完整目录边界比较。
- 解析符号链接并验证真实目标。
- 新建文件时验证真实父目录和文件名。
- 防止校验与使用之间目录/符号链接被替换（TOCTOU）。
- 读、写、删除分别检查权限。

## 10. inode 不能永久识别文件

- inode 可在不同文件系统/Btrfs 子卷重复，删除后也会复用。
- `st_dev + inode` 也不适合跨重启持久化，设备号可能变化。
- 跨重启识别文件系统使用 filesystem UUID；Btrfs 还要区分子卷。
- UUID 不能单独识别文件，也不能替代内容校验和权限检查。

## 11. Native 与 Docker 生命周期差异

Native 服务：

- `cmd/main start` 启动进程并在合理超时内验证服务真正就绪；PID 存活不等于可用。
- 失败写清晰、可执行且不含秘密的说明到 `TRIM_TEMP_LOGFILE`。
- `stop` 优雅停止并清理 PID/Socket，`status` 运行返回 0、未运行返回 3。

Docker 项目：

- fnOS 根据 `docker-project` 管理容器 start/stop。
- `cmd/main start/stop` 通常无需额外操作；`status` 仍须准确检查代表应用可用性的容器。
- `config/privilege` 只控制宿主包用户，不自动改变容器内进程身份。
- 走统一网关时，将 `${TRIM_APPDEST}` 挂入容器，并在挂载目录创建 Unix Socket。

## 12. 文件入口自动授权

文件入口声明 `fileTypes` 且应用声明 `trim.file.userAccess` 时，从文件管理器打开文件会为该文件自动创建个人授权。入口仍会收到 `path` 查询参数；自动授权不能替代路径边界与 ACL 校验。单文件授权直接来自入口结果，不会出现在目录授权查询列表中。

## 官方来源

- https://developer.fnnas.com/docs/update-log
- https://developer.fnnas.com/docs/ai-guide
- https://developer.fnnas.com/docs/faq
- https://developer.fnnas.com/docs/core-concepts/manifest
- https://developer.fnnas.com/docs/core-concepts/environment-variables
- https://developer.fnnas.com/docs/core-concepts/privilege
- https://developer.fnnas.com/docs/core-concepts/app-entry
- https://developer.fnnas.com/docs/core-concepts/gateway-registration
- https://developer.fnnas.com/docs/examples/native
- https://developer.fnnas.com/docs/examples/docker
- https://developer.fnnas.com/docs/cli/fnpack
