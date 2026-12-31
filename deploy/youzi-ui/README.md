# 柚子的公益站 · 管理端与用户端前端自动更新

## 使用记录的缓存率

本次双端界面在后端 0.2.34 上发布。前端入口为 index-WnCvIwWv.js。顶部按当前筛选范围合计，Token 列显示每次请求的命中率。两处与趋势图使用同一公式，读取缓存量除以输入、读取缓存和创建缓存之和。输出和各时长的缓存写入子项不再加到分母。没有有效输入时显示横线，按图片计次的记录仍显示图片详情。

同一后端有多份界面时，独立发布可在锁内调用 stage(meta, files, side_by_side=True) 保存带内容校验值后缀的新清单。preferred-后端提交号.json 只选择该后端对应的界面。首次发布前的配置位于 /opt/youzi-ui/before-cache-rate-20261231。此版 rollback 可恢复同一后端的上一版管理和用户界面，resume 会重新选用缓存率版。

## 上次双端发布与回退

本版包含用户工作区和管理员后台。后台保留原来的权限路由、后台开关和原版 API 逻辑。桌面端共用可收起的左侧导航，管理员保留管理菜单和个人入口。用户管理支持查看当前并发与上限。账号管理保留容量、状态与调度。用量页可展开图表。API 密钥默认每 15 秒采样可见页面的并发，支持切换间隔或手动刷新。

服务器以实际运行的后端提交为匹配依据。前端定制在单独的 GitHub Actions 工作区应用，不会改动原版 Docker 镜像内的备用界面。当前已验证的资源如下。

| 后端 | 后端提交 | 双端资源入口 |
| --- | --- | --- |
| 0.2.33 | 1f11761e7dc45e4578d23f902c562743d44fca52 | index-Dc7AlYiP.js |
| 0.2.34 | 6a467ddfbb710a70c9246b0b6215b13ba3193e89 | index-MFpBBaab.js |

状态里 console- 加后端提交号表示双端布局，layout- 表示 0.2.33 的上一版用户布局，stock 表示镜像内的原版界面。没有前缀的提交号是早期用户端定制版本。回滚只选择和现有后端匹配的入口，若前一版不兼容则回到 stock。升级前的配置保存在 /opt/youzi-ui/before-admin-wide-20261231。不要用旧的用户端安装脚本覆盖双端控制器。

此次向 main 提交的界面补丁只更新构建输入，不自动重发服务器上已部署的 6a467ddf 后端镜像。后续上游合入 main 后仍走常规部署。只有清单 scope 为 console-v1 且通过校验的资源可以替换明确列出的管理页面脚本。API、WebSocket、未列出的路径继续走原服务。

## 平时更新

仍然将业务代码合并到 bayunyouzi/sub2api2 的 main。同步上游时保留 deploy/youzi-ui、deploy/bayunzi、.github/workflows/youzi-ui.yml 和原来的发布工作流。系统只跟踪本站 main，不会主动合并第三方仓库的新版本。

1. 原版 CI 和安全检查继续控制后端镜像发布。工作流 **Build compatible Youzi web UI** 在独立检出目录用 Git 三方合并套用 site.patch，保留原版源码和原版镜像内的界面。
2. 工作流核对关键页面和 Go 路由，执行控制器测试、前端类型检查、全套 Vitest 和 Vite 构建。仅 main 的成功构建会发布带完整提交号的 youzi-web-预发布包，里面只有 web.json 和 assets.tar.gz。构建或合并失败时查看 Actions 里的具体文件与失败测试。禁止用旧文件覆盖新版核心代码。
3. 正式后端通过原有预检后，在同一部署锁下先恢复原版用户入口，保留旧静态资源。原控制器照常执行维护、快照、迁移和恢复。后端和密钥计费流程不由前端脚本接管。
4. 后端提交状态和实际运行的镜像一致才允许启用定制界面。取不到同版本制品时先使用原版界面，每五分钟重试。应用部署可能短暂停服，前端切换本身只平滑重载 Nginx。
5. 文件清单、压缩包和已安装的哈希资源不可互相冲突。切换前写入恢复记录，切换后检查首页、登录、密钥、用量、充值、控制台、管理员、公开配置和匿名鉴权。新版本检查失败会恢复匹配当前后端的安全入口，隔离该 UI 版本，不回写业务数据。
6. 若运行中的界面连续两次检查失败且后端健康，将尝试切至原版并暂停自动切回。若外部修改过 Nginx 规则，控制器停止覆盖并报错。管理员可检查日志后恢复。
7. 首次安装的提交只增加自动化文件。安装提交按专用标记跳过自动发布后端，不改变原版 CI、安全检查和日后正常业务提交的更新流程。本次布局发布也单独跳过镜像部署，main 可以暂时领先实际运行的后端。版本匹配以运行中的容器和后端部署记录为准。

## 管理命令

在服务器管理员终端运行。以下命令暂不修改线上入口。

    systemctl status youzi-ui.timer sub2api-autodeploy.timer
    python3 -B /opt/youzi-ui/controller.py status
    python3 -B /opt/youzi-ui/controller.py check
    journalctl -u youzi-ui.service -u sub2api-autodeploy.service -n 60 --no-pager

需要切换时才执行相应命令。stock 切到当前后端内置原版并保持。rollback 尝试恢复上次匹配的入口，跨版本时自动回到内置原版。resume 解除保持和失败隔离，重新核验后切到匹配的定制包。sync 只执行一次常规检查，尊重暂停和失败状态。

    python3 -B /opt/youzi-ui/controller.py stock
    python3 -B /opt/youzi-ui/controller.py rollback
    python3 -B /opt/youzi-ui/controller.py resume
    python3 -B /opt/youzi-ui/controller.py sync

不要用旧的删除 Nginx include 的脚本进行常规回滚。控制器需要该 include 继续提供历史资源。后端升级和快照恢复仍按 deploy/bayunzi/README.md 操作，已提交新写入后不能用旧快照覆盖数据。

## 维护定制

site.patch 包含双端布局。bundle.py 的 ADMIN_VIEWS 只允许经过核验的管理视图。若新增管理路由，需要分别核对构建清单、控制器的 ADMIN_ROUTES 及服务器端控制器。在干净的临时检出目录执行以下命令检查当前补丁。必须保留上游基线对象，建议完整克隆。发生冲突时逐个处理文件，检查原版新增功能和授权条件，然后显式暂存改动，重新生成带完整对象号的补丁。不要在日常工作目录直接执行合并。

    python3 deploy/youzi-ui/bundle.py apply
    git diff --cached --full-index --binary --output=deploy/youzi-ui/site.patch -- frontend/src

仅把重制后的补丁及有意调整的测试、接口清单带回发布分支。若原版改变接口、路由或入口标记，需要先做人工适配并通过检查。未来仅更新布局时也按此方式生成补丁。构建目录为 frontend/dist，资源前缀为 /youzi-ui/v1/。

## 安装边界

安装脚本仅面向已核对的服务器基线和原维护规则，首次安装执行 install.py。它通过 systemd 的 youzi-ui.conf 接入原部署服务；原控制器文件不改。以后改动服务器控制器需要单独审核并安装，服务器不会下载并执行发布包内的程序。改动原后端部署控制器时还需重新审查桥接兼容性及固定校验值。历史前端文件保留供打开中的浏览器和回滚使用，定期关注磁盘占用。

验证工具 smoke.py 接收带 web.json 和 assets.tar.gz 的目录，需要服务器上已归档的基线 Nginx 规则。使用临时本机 Nginx 测试切换、回滚、恢复和旧资源可达性，不修改正式入口。测试不执行真实支付、模型请求或用户写操作。
