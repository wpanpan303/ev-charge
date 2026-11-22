# 本机官方原始数据

原始文件位置读取config/base.yaml的paths.raw_data；不随Git上传。
首次使用运行python -m src.data.prepare --prompt-token，或直接以真实模式启动项目。
程序使用本机.env中的ACN_TOKEN从https://ev.caltech.edu/dataset.html所列官方API下载全部分页。
旁边的.source.json保存查询、下载时间、总数及SHA256，.pages目录保留原始分页响应。
已有原始文件不覆盖。清洗产物和manifest在每台电脑本地生成；用户令牌不进入配置摘要或Git。
人工联调样例只存data/fixtures，不能当官方记录运行。
