# FRP 入口加固

独立运维补丁，基线为 github.com/fatedier/frp v0.72.0，Go 模块校验值为
`h1:BP0T6a0gdCqQoFP3iKngQMUtiTcHwvEGKtTb+uNYvaA=`。在独立的可写源码副本执行，OPS 指向当前文档目录。使用 Go 1.26.12，构建缓存和临时目录放在项目 .data 下。

```sh
patch -p1 < "$OPS/control.patch"
go test -tags noweb ./pkg/msg ./server ./client
for role in frpc frps; do
  CGO_ENABLED=0 go build -trimpath -tags "$role,noweb" -o "$role-new" "./cmd/$role"
done
python3 "$OPS/recovery.py"
```

控制消息入队、写入及客户端工作连接注册写入各限 8 秒。控制通道阻塞时断开并重连，工作连接注册后清除写期限，业务传输不设此期限。服务端等待工作连接从申请开始计时，控制会话关闭时退出等待。测试仅暂停本机临时服务端，检查心跳超时和转发恢复。

两端关闭 tcpMux，使用 TLS 和独立随机共享令牌，校验登录、心跳和工作连接。客户端每 10 秒发心跳，30 秒未收到响应重连，首次登录失败继续重试，拨号超时 6 秒，预留 3 条工作连接。服务端 40 秒未收到心跳清理会话，等待工作连接 8 秒。双方 TCP 保活间隔设为 10 秒。密钥只放在受限配置文件内。

发布前核对所有客户端、代理和监听端口，两端分别执行 verify -c 配置文件。保留原单元和二进制，用 systemd 覆盖 ExecStart，设置定时回滚。同步重启后验证三个监听端口、页面响应、心跳和重连，再取消回滚。失败时两端同步撤销本次覆盖，daemon-reload 后重启，检查原配置恢复。旧配置缺少令牌，回滚后需尽快恢复认证。
