# LoveStory 相册档案与时间线

iCloud 私有共享相册是内容来源。服务器上的 `images/` 保存有媒体级互动的本地镜像，`html/` 可以从镜像重新生成。

| 路径 | 内容 |
| --- | --- |
| `images/` | 有直接留言或表情的中等尺寸照片、视频和同名 JSON sidecar |
| `state/` | 同步游标、相册索引、单独保存的帖子级互动，以及之前已下载但未入选的媒体 |
| `session/` | 持久化 iCloud 登录会话 |
| `scripts/` | 同步、离线构建、网页模板和预览代码 |
| `html/` | 可重建的静态站及网页媒体 |
| `tmp/` | 可重建的依赖、预览令牌、锁和中间文件 |

## 准备构建环境

```sh
umask 077
python3 -m venv tmp/venv
tmp/venv/bin/python -m pip install -r scripts/requirements.txt
```

## 增量同步

```sh
python3 -B scripts/icloudpd_story.py sync --album 'Your Shared Album'
```

同步脚本增量读取相册记录，只有 iCloud 将文字留言或表情直接关联到某项媒体时，才下载这项媒体。照片优先使用 iCloud 的中等尺寸 JPEG，缺少时暂用原图并标记待替换。同步会定期检查这些照片，中等尺寸可用时自动替换。地球仪显示另外生成的 144px 小图。视频和实况组件优先使用中等视频版本，缺少时选择小尺寸。连可用的回退版本也没有时，仍发布留言，照片位置显示「暂缺清晰预览」。有表情而无文字也会入选。媒体的 JSON 保存时间、文件名和直接关联的互动。只关联到帖子的互动在 `state/post-interactions.json` 里按帖子保存一次。

单相册使用 CloudKit 返回的 `CPLAsset.recordName` 作为本地主键及文件名主干。例如同一张实况照片对应 `<recordName>.heic`、`<recordName>.mov` 和 `<recordName>.json`。普通视频对应 `<recordName>.mov` 和 `<recordName>.json`。照片扩展名来自实际媒体类型。记录标识在这册中为 UUID，保持 iCloud 返回的原始拼写。历史缓存可以在核对 iCloud 文件签名与大小后清理。

`zoneID` 只保留在同步状态文件中，用于请求 CloudKit 和验证游标属于此相册。媒体文件名和 sidecar 无需携带它。同一相册的媒体版本用 sidecar 内的资源校验标识与字节数判断。评论使用同一条区级增量游标，按 iCloud 评论记录 ID 更新；删除记录从相应 sidecar 移除。遇到 Apple 明确报告游标过期时自动重建元数据索引，也可手动加 `--full-rescan`。缓存媒体仍可复用。远端移除或不再有直接互动的媒体会移到 `state/unselected-media/`，并标记为 `removed` 或 `unselected`。文件仍可恢复。后来获得直接留言或表情的素材可复用已经保留的媒体。

## 离线生成

```sh
tmp/venv/bin/python -B scripts/build_timeline.py
```

生成器读取 `images/` 中的入选媒体和 JSON。可以在没有 Apple 登录会话和同步游标的情况下重建整个 `html/`。

实况照片点击 LIVE 后使用 Apple LivePhotosKit JS 播放。苹果提供的中等尺寸 MOV 保留实况元数据，网页兼容视频使用 H.264 MP4。Apple 播放器不可用时使用普通视频控件。[Apple LivePhotosKit JS](https://developer.apple.com/documentation/LivePhotosKitJS)

私有 Python 预览只提供 `html/` 内的生成页面、播放器和指定媒体文件。浏览器通过本机 SSH 转发访问，服务使用 `tmp/preview-token` 校验预览链接。`tmp/` 可在同步、构建和预览任务停止后清理。此操作会使旧预览令牌失效，但已同步媒体和生成站点不受影响。

## 公网部署

Nginx 可以通过 HTTPS 提供项目生成的 `html/` 目录。受邀浏览器打开根路径的 `?token=…` 邀请链接后会取得仅限此域名的 Cookie，并跳转到无查询参数的首页。所有页面与媒体都检查同一个 Cookie。邀请和会话令牌保存在宿主机的 Nginx 私有配置中。

时间线每页生成 8 条回忆。若 Nginx 使用静态文件白名单，请在相同的 Cookie 保护下放行 `/timeline.js`、`/memory-pages.json` 和 `/memories-[1-9][0-9]*\.html`。 Our World 使用 `/d3-geo.min.js`。 地点详情沿用相同的 Cookie 保护，放行 `/world-[a-f0-9]{24}\.html`。Nginx 可对 CSS、JavaScript、JSON 和 GeoJSON 启用 gzip，图片与视频继续按原格式提供。

宿主机将项目目录和私有 `tmp/` 设为继承 `www-data` 发布组。构建脚本只给最终发布目录和其中的静态资源授予组读取权限。相册档案、登录会话以及同步状态保持私有权限。每次运行构建命令成功后，新版本由 Nginx 直接提供。

## 三个页面

- **Our Memories** 显示入选的照片、视频和互动。
- **Our List** 优先读取本机的 `content/our-list.md`，否则读取版本库里的示例清单。个人清单由 Git 忽略。
- **Our World** 从入选照片的原文件读取 EXIF GPS，支持 JPEG 和 HEIC。网页坐标保留两位小数，点位显示 144px 的照片缩略图，可连接到相应回忆。没有坐标的素材仍出现在时间线。

地球采用正射投影，在浏览器本地绘制。支持拖动旋转、双指和鼠标滚轮缩放。底图是 Natural Earth 1:110m 陆地数据，D3 及其许可证随站点生成。地图和位置数据通过现有的站点认证加载，构建和浏览不需要第三方地图 API。[Natural Earth](https://www.naturalearthdata.com/downloads/110m-physical-vectors/) · [Pillow EXIF GPS](https://pillow.readthedocs.io/en/stable/reference/Image.html#PIL.Image.Exif.get_ifd)

## icloudpd 伴随命令

`scripts/icloudpd_story.py` 在独立进程里调用上游的 `icloudpd --auth-only`，通过 `--cookie-directory` 复用登录结果。共享相册的同步、媒体选择和网页生成留在这个项目。

```sh
python3 -B scripts/icloudpd_story.py check
python3 -B scripts/icloudpd_story.py sync
python3 -B scripts/icloudpd_story.py auth --username '你的 Apple Account'
```

可用 `auth --icloudpd-bin /path/to/icloudpd` 选择其他上游安装。升级上游后，先运行 `check`，再运行一次 `sync` 确认 cookie 兼容性。安装版本只公开了 `icloud` 和 `icloudpd` 两个命令入口，未发现受支持的插件加载接口。

## 自动同步与发布

将 `deploy/local.example.json` 复制为项目根目录下的 `.lovestory.json`，填入本地相册名。也可通过 `--album` 指定相册。已经登录的情况下，可用带有构建依赖的 Python 启动守护进程。

```sh
tmp/venv/bin/python -B scripts/icloudpd_story.py sync --daemon
```

每轮增量同步和可能的构建结束后，等待 30 秒再运行。输入未变化时跳过构建；同步或构建异常时保留上一版站点，记录错误并重试。

systemd 部署使用 `deploy/lovestory-sync.service.in`，替换项目目录、用户组和已安装构建依赖的 Python 路径。安装后可用 `systemctl enable --now lovestory-sync.service` 启动并启用开机自启，用 `journalctl -u lovestory-sync.service` 查看结果。

标题和副标题位于 `scripts/data/page-copy.json`。构建时重新读取，自动同步会在下一轮发布改动。修改 Python 构建逻辑后重启 systemd 服务。

`scripts/data/d3-geo.min.js` 由 `d3-geo@3.1.1` 和它的依赖打包生成。更新时，在临时目录里用 `esbuild@0.25.12` 打包一个只导出 `geoArea`、`geoDistance`、`geoGraticule`、`geoOrthographic` 和 `geoPath` 的入口，参数为 `--bundle --minify --format=iife --global-name=d3`。
