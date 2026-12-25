# 临时：读过的试挑摆上页面，硬凑的那几处拿掉。不调模型，合并前删掉。
w() { python -m researchlib.filings.in_their_words "$@" < /dev/null; }
many() { how=$1; shift; for one in "$@"; do set -- "$@" --company "$one"; shift; done; w --promote --only "$how" "$@"; }
many words 台积电 携程 李宁 贝壳 蔚来 中国中免 可口可乐 理想汽车 耐克 星巴克 超威半导体 高通 小鹏汽车 隆基绿能 分众传媒 谷歌 奈飞 英特尔
many theses 谷歌 Meta 迪士尼 奈飞 耐克 可口可乐 沃尔玛 超威半导体 星巴克 高通 英伟达 阿里巴巴
w --drop 咖啡价格 --only words --company 星巴克
w --drop 成员单位存款 --only words --company 贵州茅台
w --drop 游戏下滑 --only words --company 哔哩哔哩
w --drop 子行兜底 --only words --company 摩根大通
w --drop 自研游戏下滑 --only words --company 网易
w --drop 安踏利润率 --only words --company 安踏体育
w --drop KLN货代 --only words --company 顺丰控股
