"""美股财报是英文，提问用中文：给常见的科目和指标配上中文。

只认列在这里的词，不翻译、不调模型，和公司无关。配的中文写在检索用的段落里，放在〔〕里跟在英文词后面：
「Net sales〔净销售收入〕：…」「gross margin percentage〔毛利率〕 increased」。〔〕里都是本站加的字，官方的字一个不动，
摘原话、核引语时先用 as_filed 去掉。改了这里的词要把 convert.VERSION 加一，当晚全部重切。
"""

from __future__ import annotations

import re
from collections.abc import Iterable

# 行名、小标题整个就是这个意思才配。「Total …」「…, net」不用另写，见 label_zh。
_LABELS: tuple[tuple[str, str], ...] = (
    # 利润表
    ("net sales|net operating revenues", "净销售收入"),
    ("sales", "销售收入"),
    ("revenues?|(?:operating|sales) revenues?", "收入"),
    ("net revenues?", "净收入"),
    ("membership fees|subscription (?:revenues?|fees)", "会员费收入"),
    ("membership and other income", "会员费及其他收入"),
    ("costs? of (?:sales|goods sold|products sold)|merchandise costs", "销售成本"),
    ("costs? of (?:net )?revenues?|cost of services", "营业成本"),
    ("gross (?:margins?|profit)", "毛利"),
    ("gross (?:margin|profit) (?:percentage|rate)|gross (?:margin|profit) as a percentage of .*", "毛利率"),
    ("operating expenses", "经营费用"),
    ("expenses", "费用"),
    ("(?:operating )?costs and expenses", "成本和费用"),
    ("research(?:,| and) development(?: and engineering)?(?: expenses?)?|product development(?: expenses?)?",
     "研发费用"),
    ("technology and infrastructure", "技术与基础设施费用"),
    ("technology and content", "技术与内容费用"),
    ("technology and development", "技术与开发费用"),
    ("selling, (?:informational|general)(?:,)? and administrative(?: expenses?)?|sg&a(?: expenses?)?",
     "销售、一般及行政费用"),
    ("(?:sales|selling)(?: and|, and|,) marketing(?: expenses?)?|marketing(?: and sales)?(?: expenses?)?"
     "|selling expenses?", "销售与营销费用"),
    ("general and administrative(?: expenses?)?", "一般及行政费用"),
    ("fulfillment", "履约费用"),
    ("depreciation(?:,)? (?:depletion )?and amortization(?: expenses?)?(?: of .*)?", "折旧与摊销"),
    ("depreciation, amortization,? and other", "折旧、摊销及其他"),
    ("depreciation, amortization,? and impairment", "折旧、摊销及减值"),
    ("depreciation(?: expenses?)?(?: of property.*)?", "折旧"),
    ("amortization of (?:streaming )?content(?: assets)?", "内容资产摊销"),
    ("amortization of (?:operating lease )?right-of-use assets", "使用权资产摊销"),
    ("amortization of (?:acquisition-related |acquired |purchased |other )?intangible(?:s| assets)", "无形资产摊销"),
    ("amortization(?: expenses?)?(?: of .{3,40})?", "摊销"),
    ("restructuring(?: and other)?(?: charges| costs)?", "重组费用"),
    (r"(?:operating (?:income|profit|earnings)|(?:income|profit|earnings) from operations)(?: \(loss\))?|operating loss"
     r"|(?:loss|income \(loss\)) from operations", "经营利润"),
    ("operating margin", "经营利润率"),
    ("other operating expenses?", "其他经营费用"),
    (r"other (?:operating )?(?:income|expenses?)(?:[/ ]{0,2}\((?:expenses?|loss)\))?", "其他收支"),
    ("interest and other(?: income)?", "利息和其他收支"),
    ("interest expenses?(?: on .*)?", "利息支出"),
    ("interest income", "利息收入"),
    ("interest and dividends? income|interest, dividend and other investment income", "利息和股息收入"),
    ("interest and investment income", "利息和投资收入"),
    (r"(?:income|earnings|profit)(?: \(loss\))?(?: from continuing operations)? before "
     r"(?:provision for |provision \(benefit\) for |benefit from )?"
     r"(?:income )?tax(?:es)?.*", "税前利润"),
    (r"(?:provision (?:for|\(benefit\) for)|benefit from \(provision for\)|\(?provision for\)? ?(?:\(benefit from\))?) "
     r"income taxes|income tax(?:es| expenses?| provision)(?: \(benefit\))?", "所得税"),
    ("effective tax rate", "有效税率"),
    (r"(?:consolidated )?net (?:income|earnings|profit)(?: \(loss\))?(?: including non-?controlling interests?)?"
     r"|net loss"
     r"|(?:net )?(?:(?:income|profit)(?: \(loss\))?|\(?loss\)?(?: profit| income)?) for the (?:year|period)", "净利润"),
    (r"(?:consolidated )?net (?:income|earnings|loss).* attributable to (?:redeemable )?"
     r"(?:non-?controlling|minority).*",
     "少数股东损益"),
    # 「attributable to BHE」是伯克希尔下面一家子公司的，叫「归属公司股东」就认错了人。
    (r"(?:consolidated )?net (?:income|earnings|loss(?:es)?|\(?loss\)?)(?: \(loss\))? attributable to "
     r"(?:.* )?(?:common|ordinary) (?:share|stock)(?:holder|owner)s.*", "归属普通股股东的净利润"),
    (r"(?:consolidated )?net (?:income|earnings|loss(?:es)?|\(?loss\)?)(?: \(loss\))? attributable to "
     r"(?:.* )?(?:share|stock)(?:holder|owner)s.*", "归属公司股东的净利润"),
    (r"(?:consolidated )?net (?:income|earnings|\(?loss\)?)(?: \(loss\))? attributable to (?!participating\b).*",
     "归属母公司的净利润"),
    (r"(?:(?:basic|diluted) )?(?:net )?(?:income|earnings)(?: \(loss\))? per .*(?:share|ads).*", "每股收益"),
    ("(?:cash )?dividends?(?: declared)? per .*share.*", "每股股息"),
    ("(?:cash )?dividends?(?: declared)?", "股息"),
    # 资产负债表
    ("assets", "资产"),
    ("current assets", "流动资产"),
    ("non-?current assets", "非流动资产"),
    (r"cash\b.{0,60}\bbeginning of (?:the )?(?:period|year|quarter)", "期初现金"),
    (r"cash\b.{0,60}\bend of (?:the )?(?:period|year|quarter)", "期末现金"),
    ("cash and cash equivalents(?:, .*)?", "现金及现金等价物"),
    ("cash, cash equivalents,? and (?:marketable securities|short-term investments)", "现金及短期投资"),
    ("cash, cash equivalents,? and restricted cash.*", "现金及受限资金"),
    ("(?:short-term |current )(?:marketable securities|investments?)", "短期投资"),
    ("marketable securities", "有价证券"),
    ("investments", "投资"),
    ("(?:long-term|non-?current) (?:marketable securities|investments)|equity (?:and other )?investments", "长期投资"),
    ("(?:accounts|trade) receivables?|receivables|accounts and notes receivable", "应收账款"),
    ("vendor non-trade receivables", "供应商非贸易应收款"),
    ("inventor(?:y|ies)|merchandise inventories", "存货"),
    ("prepaid expenses(?: and other(?: current assets)?)?", "预付及其他流动资产"),
    ("other current assets", "其他流动资产"),
    ("property(?:, plant,?)? and equipment|property, plant and equipment|property and equipment", "固定资产"),
    ("operating lease (?:right-of-use )?assets|right-of-use assets", "租赁使用权资产"),
    ("goodwill", "商誉"),
    ("(?:identifiable |acquired |acquisition-related |other )?intangible assets", "无形资产"),
    ("deferred (?:income )?tax assets", "递延所得税资产"),
    ("other (?:non-?current |long-term )assets", "其他非流动资产"),
    ("other assets", "其他资产"),
    ("liabilities", "负债"),
    ("current liabilities", "流动负债"),
    ("non-?current liabilities|long-term liabilities", "非流动负债"),
    ("accounts payable|trade payables?", "应付账款"),
    ("accounts payable and (?:other )?accrued (?:expenses|liabilities).*", "应付账款及应计费用"),
    ("accounts payable and other (?:current )?liabilities.*", "应付账款及其他负债"),
    ("accounts payable, (?:accruals|accrued)(?: expenses| liabilities)? and other(?: current)? liabilities.*",
     "应付账款、应计费用及其他负债"),
    ("accrued (?:expenses|liabilities)(?: and .*)?", "应计费用"),
    ("accrued (?:salaries|wages|compensation|payroll)(?: and .*)?", "应付职工薪酬"),
    ("(?:short-term |long-term |current )?(?:deferred|unearned) (?:revenues?|income|membership fees)(?:, .*)?"
     "|contract liabilities", "递延收入（合同负债）"),
    ("commercial paper", "商业票据"),
    ("short-term (?:debt|borrowings)|current portion of .*(?:debt|borrowings).*|current maturities of .*"
     "|long-term debt,? (?:due within one year|current (?:portion|maturities))"
     "|(?:convertible |senior )*notes(?: payable)?, current(?: portion)?", "短期债务"),
    ("(?:long-term|term) debt(?:,? .*)?|long-term (?:borrowings|notes payable)|convertible (?:senior )?notes.*"
     "|debt(?: and finance leases)?, net of current portion", "长期债务"),
    ("borrowings", "借款"), ("notes payable and other borrowings", "票据和其他借款"),
    ("(?:long-term )?operating lease liabilities|lease liabilities", "租赁负债"),
    ("other current liabilities", "其他流动负债"),
    ("other (?:non-?current |long-term )liabilities", "其他非流动负债"),
    ("other liabilities", "其他负债"),
    ("retained earnings(?: \\(accumulated deficit\\))?", "留存收益"),
    ("accumulated deficit", "累计亏损"),
    ("treasury stock.*", "库存股"),
    ("additional paid-in capital|capital in excess of par value", "资本公积"),
    ("(?:share|stock)(?:holders|owners)[’'] equity|equity", "股东权益"),
    ("liabilities and (?:(?:share|stock)(?:holders|owners)[’'] )?equity", "负债和股东权益"),
    # 现金流量表
    (r"(?:(?:net )?(?:change in )?cash .{0,60})?operating activities", "经营活动现金流"),
    (r"(?:(?:net )?(?:change in )?cash .{0,60})?investing activities", "投资活动现金流"),
    (r"(?:(?:net )?(?:change in )?cash .{0,60})?financing activities", "筹资活动现金流"),
    ("free cash flows?", "自由现金流"),
    ("(?:payments for acquisition of|purchases? of|additions to|expenditures for) property.*|capital expenditures?",
     "资本开支"),
    ("(?:share|stock|equity)-based compensation(?: expense)?", "股权激励"),
    ("(?:payments? for |payments? of )?(?:cash )?dividends?(?: paid)?(?: and dividend equivalents)?", "派发股息"),
    ("(?:payments? for )?(?:repurchases?|purchases?) of (?:common|capital|treasury) (?:stock|shares).*"
     "|share repurchases?|repurchases of .*common stock.*|acquisitions? of treasury stock", "回购股票"),
    # 管理层讨论和附注里常见的小标题
    ("results of operations", "经营成果"),
    ("overview|executive overview|company overview|business overview", "概况"),
    ("liquidity and capital resources|capital resources|liquidity", "流动性和资金来源"),
    ("segment (?:information|results|reporting|operating performance).*|segment information and geographic data",
     "分部信息"),
    ("geographic (?:information|areas?|data|breakdown).*|revenues? by geography", "按地区的收入"),
    ("revenues? recognition", "收入确认"),
    ("leases", "租赁"),
    ("debt", "债务"),
    ("contractual obligations.*", "合同义务"),
    ("subsequent events?", "期后事项"),
    ("acquisitions?(?: and divestitures?)?|business combinations?", "并购"),
    ("competition", "竞争"),
    ("seasonality|business seasonality.*", "季节性"),
    ("human capital(?: .*)?|employees|our people", "员工"),
    ("supply chain", "供应链"), ("supply of components", "零部件供应"), ("manufacturing", "制造"),
    ("manufacturing, service and retailing", "制造、服务和零售"), ("service and retailing", "服务和零售"),
    ("customers?", "客户"),
    ("advertising(?: revenues?)?", "广告"),
    ("(?:net )?foreign (?:currency )?exchange (?:.{0,20}?)(?:gains?|loss(?:es)?)\\b.*"
     "|(?:net )?foreign currency (?:transaction |remeasurement )?\\(?(?:gains?|loss(?:es)?)\\b.*", "汇兑损益"),
    ("(?:net )?foreign currency translation.*", "外币折算差额"),
    ("foreign (?:exchange|currency)(?: \\w+)? (?:contracts|derivatives).*", "外汇合约"),
    ("foreign (?:exchange|currency).*|effects? of foreign.*", "汇率影响"),
    ("tariffs?(?: and .*)?", "关税"),
    ("outlook|guidance|business outlook", "展望"),
    ("comparable (?:store )?sales|same-store sales|comparable sales", "同店销售"),
    # 存货、固定资产、无形资产这几张明细表
    ("raw materials(?: and supplies)?", "原材料"),
    ("work[ -]in[ -](?:process|progress)", "在制品"),
    ("finished (?:goods|products)", "产成品"),
    ("land", "土地"),
    ("buildings", "房屋"),
    ("land and buildings", "土地和房屋"),
    ("buildings and (?:building )?improvements", "房屋及改良"),
    ("leasehold improvements", "租入资产改良"),
    ("machinery and equipment", "机器设备"),
    ("computer equipment", "计算机设备"),
    ("computer equipment and software", "计算机设备和软件"),
    ("furniture,? (?:and )?fixtures(?:,? and (?:other|equipment))?", "家具和装置"),
    ("(?:capital )?(?:construction|work)[ -]in[ -](?:process|progress)", "在建工程"),
    ("accumulated depreciation", "累计折旧"),
    ("accumulated amortization", "累计摊销"),
    ("accumulated depreciation and amortization", "累计折旧和摊销"),
    ("property(?:, plant,?)? and equipment, gross|gross property, plant,? and equipment", "固定资产原值"),
    ("long-lived assets", "长期资产"),
    ("customer relationships", "客户关系"),
    ("developed technology", "已开发技术"),
    ("trade ?marks?", "商标"),
    ("trade ?names?", "商号"),
    ("trade ?(?:marks?|names?) and trade ?(?:marks?|names?)", "商标和商号"),
    ("patents", "专利"),
    ("(?:finite|definite)-lived intangible assets", "使用寿命有限的无形资产"),
    ("indefinite-lived intangible assets", "使用寿命不确定的无形资产"),
    # 资产负债表上不太常问的
    ("restricted cash", "受限资金"),
    ("marketable debt securities", "可流通债券"),
    ("marketable equity securities", "可流通股票"),
    ("non-?marketable (?:equity )?(?:securities|investments)", "非上市股权投资"),
    ("equity[ -]method investments", "权益法投资"),
    ("prepaid expenses and other assets", "预付及其他资产"),
    ("contract assets", "合同资产"),
    ("other receivables", "其他应收款"),
    ("amounts? due from related parties", "应收关联方款项"),
    ("amounts? due to related parties", "应付关联方款项"),
    ("assets held for sale", "持有待售资产"),
    ("liabilities held for sale", "持有待售负债"),
    ("loans", "贷款"),
    ("allowances? for credit losses", "信用损失准备"),
    ("allowances? for loan losses", "贷款损失准备"),
    ("accrued and other(?: current)? liabilities", "应计及其他负债"),
    ("income tax(?:es)? payable", "应交所得税"),
    ("taxes payable", "应交税费"),
    ("(?:net )?deferred (?:income )?tax liabilit(?:y|ies)", "递延所得税负债"),
    ("deferred (?:income )?tax(?:es)?", "递延所得税"),
    (r"commitments and contingencies(?: \([^()]*\))?", "承诺及或有事项"),
    ("purchase (?:obligations|commitments)", "采购承诺"),
    ("preferred stock(?:,.*)?", "优先股"),
    ("common stock and (?:additional )?paid-in capital.*", "普通股股本和资本公积"),
    ("(?:common stock|ordinary shares)[, ].*par value.*", "普通股股本"),
    ("non-?controlling interests?", "少数股东权益"),
    (r"accumulated other comprehensive (?:income|\(?loss\)?).*", "累计其他综合损益"),
    ("working capital", "营运资金"),
    ("thereafter", "以后年度"),
    # 利润表
    ("net interest income", "净利息收入"),
    ("non-?interest (?:revenues?|income)", "非利息收入"),
    ("provisions? for credit losses", "信用损失计提"),
    ("net charge-offs", "净核销"),
    ("interest", "利息"),
    (r"interest, net|interest (?:\(income\) expense|expense \(income\)), net", "利息净支出"),
    (r"interest income \(expense\)", "利息收支"),
    ("interest income and other", "利息和其他收入"),
    (r"interest and other (?:\(income\) expense|income \(expense\)|expense \(income\))", "利息和其他收支"),
    (r"other \((?:income|expenses?)\) (?:income|expenses?)", "其他收支"),
    ("other revenues?", "其他收入"),
    ("loss(?:es)? before (?:provision for )?income tax(?:es)?", "税前利润"),
    (r"income tax(?:es)? (?:\((?:benefit|provision|expense)\) (?:benefit|provision|expense)"
     r"|(?:benefit|provision) \((?:benefit|provision|expense)\)|benefit)", "所得税"),
    ("effective income tax rate", "有效税率"),
    (r"other comprehensive (?:income|loss)(?:[ /]{1,2}\(loss\))?(?:, net of tax(?:es)?)?", "其他综合损益"),
    ("weighted[ -]average (?:number of )?(?:common |ordinary )?shares(?: outstanding)?", "加权平均股数"),
    # 现金流量表
    ("adjustments to reconcile .{0,120}(?:operating activities|operations|operating cash flows)",
     "净利润调节为经营活动现金流"),
    ("(?:net )?changes? in (?:certain )?(?:operating )?assets and liabilities(?:, net of .*)?", "营运资产和负债的变动"),
    ("(?:effects?|impacts?) of (?:changes in )?(?:currency )?exchange rates?.*|exchange rate effects? on cash.*",
     "汇率影响"),
    ("purchases of (?:marketable |available-for-sale )?equity securities", "购买股票"),
    ("(?:proceeds from )?sales? of (?:marketable |available-for-sale )?equity securities", "出售股票"),
    ("purchases? of (?:(?:marketable|available-for-sale|debt) )*securities"
     "|purchases? of (?:short-term |long-term |other )?investments", "购买投资"),
    ("(?:proceeds from )?sales? of (?:(?:marketable|available-for-sale|debt) )*securities"
     "|(?:proceeds from )?sales? of (?:short-term |long-term |other )?investments", "出售投资"),
    ("(?:proceeds from )?maturities of (?:(?:marketable|available-for-sale|debt) )*securities"
     "|(?:proceeds from )?maturities of (?:short-term |long-term |other )?investments", "投资到期收回"),
    ("(?:proceeds from )?(?:sales and maturities|maturities and sales) of "
     "(?:(?:(?:marketable|available-for-sale|debt) )*securities|(?:short-term |long-term |other )?investments)",
     "出售投资和到期收回"),
    ("(?:cash paid for |payments for )?(?:business )?(?:acquisitions?|combinations?)(?: of (?:businesses|companies))?"
     ", net of cash acquired", "并购支付的现金"),
    ("other investing activities", "其他投资活动"),
    ("other financing activities", "其他筹资活动"),
    ("other operating activities", "其他经营活动"),
    ("proceeds from (?:the )?(?:issuances? of )?(?:(?:long-term|short-term|term|senior|convertible) )*"
     "(?:debt|borrowings|notes)(?:, net.*)?", "举债收到的现金"),
    ("(?:re)?payments? of (?:(?:long-term|short-term|term|senior|convertible) )*(?:debt|borrowings|notes)", "偿还债务"),
    ("principal payments on finance leases", "偿还融资租赁"),
    ("proceeds from (?:the )?issuances? of (?:common |ordinary )?(?:stock|shares).*", "发行股票收到的现金"),
    ("proceeds from (?:the )?exercises? of stock options", "员工行权收到的现金"),
    ("(?:taxes paid|payments? (?:for|of) taxes) related to net share settlements? of .*", "代扣员工股票的税"),
    ("cash paid (?:during the (?:period|year) )?for interest(?:, net.*)?|interest paid", "支付的利息"),
    ("cash paid (?:during the (?:period|year) )?for (?:income )?taxes(?:, net.*)?|income tax(?:es)? paid(?:, net.*)?",
     "支付的所得税"),
    ("supplemental (?:cash flow (?:information|data|disclosures?)|disclosures?(?: of cash flow information)?)",
     "现金流量补充资料"),
    ("non-?cash investing and financing activities", "不涉及现金的投资和筹资"),
    (r"(?:net )?(?:(?:in|de)crease|change)s?(?:[ /]{0,2}\((?:in|de)crease\))? in cash\b"
     r"(?!.*\b(?:classified|held for sale)\b).*", "现金净变动"),
    ("interest received", "收到的利息"),
    ("(?:proceeds from )?(?:sales?|disposals?) of property.*", "处置固定资产收到的现金"),
    # 各家利润表、分部表上每一期都写的
    ("(?:as an? )?(?:percentage|percent|%) of (?:total )?(?:net )?(?:revenues?|sales)", "占收入的比例"),
    ("percentage change from comparable period", "同比变动"),
    ("products?", "产品"), ("services?", "服务"),
    ("services? and other", "服务及其他"), ("subscriptions and services", "订阅和服务"),
    (r"segment operating (?:income|profit)(?: \(loss\))?", "分部经营利润"),
    (r"(?:earnings|income)(?: \(loss\))? before interest and taxes", "息税前利润"),
    ("income from continuing operations", "持续经营净利润"),
    ("(?:income|loss) from discontinued operations.*", "终止经营损益"),
    ("other costs and expenses", "其他成本和费用"),
    ("impairment charges", "减值"), ("restructuring and impairments?(?: charges)?", "重组和减值费用"),
    ("acquisition-related(?: and other)? costs", "并购相关费用"),
    ("(?:income|earnings) from equity (?:method )?investees|equity in the income of investees"
     "|share of results of equity investees|equity method earnings", "联营公司损益"),
    ("selling, general, administrative and other", "销售、管理及其他费用"),
    ("selling and administrative expenses?", "销售及管理费用"),
    ("operating, selling, general and administrative expenses", "运营、销售及管理费用"),
    ("demand creation expenses?", "营销费用"), ("operating overhead expenses?", "运营管理费用"),
    ("store operating expenses", "门店运营费用"), ("product and distribution costs", "产品和分销成本"),
    ("company-operated stores", "自营门店"), ("licensed stores", "授权门店"),
    ("sales to wholesale customers", "批发收入"), ("sales through (?:nike direct|direct to consumer)", "直营收入"),
    ("footwear", "鞋"), ("apparel", "服装"),
    ("wearables, home and accessories", "可穿戴设备、家居和配件"),
    ("subscription and affiliate fees", "订阅费和渠道费"), ("theme park admissions", "主题乐园门票"),
    ("programming and production costs", "节目制作成本"), ("content sales", "内容销售"),
    ("merchandise licensing", "商品授权"), ("resorts and vacations", "度假村和度假产品"),
    ("retail and wholesale sales of merchandise, food and beverage", "商品和餐饮销售"),
    ("corporate and unallocated shared expenses", "总部及未分摊费用"),
    ("online marketing services and others", "在线营销服务及其他"), ("transaction services", "交易服务"),
    ("payables? to merchants", "应付商家款项"), ("merchant deposits", "商家保证金"),
    ("customer advances and deferred revenues?", "客户预付款及递延收入"),
    ("receivables from online payment platforms", "应收在线支付平台款项"),
    ("prepayments and other current assets", "预付及其他流动资产"),
    ("convertible bonds", "可转换债券"), ("convertible bonds, current portion", "可转换债券（一年内到期）"),
    ("statutory reserves", "法定公积金"),
    ("automotive sales", "汽车销售"), ("automotive leasing", "汽车租赁"),
    ("energy generation and storage", "发电和储能"),
    ("semiconductor solutions", "半导体解决方案"), ("infrastructure software", "基础设施软件"),
    ("family of apps", "旗下各个应用"), ("employee compensation(?: and benefits)?", "员工薪酬"),
    ("other operating charges", "其他经营支出"),
    ("concentrate operations", "浓缩液业务"), ("finished product operations", "成品饮料业务"),
    ("dividends? payable", "应付股息"), ("accrued income taxes", "应交所得税"),
    ("long-term income taxes", "长期应交所得税"), ("long-term taxes payable", "长期应交税费"),
    # 银行
    ("non-?interest expenses?", "非利息支出"), ("compensation expense", "薪酬支出"),
    ("pre-provision profit", "拨备前利润"), ("overhead ratio", "成本收入比"),
    ("principal transactions", "自营交易"), ("asset management fees", "资产管理费"),
    ("investment banking fees", "投资银行手续费"), ("card income", "银行卡收入"),
    ("lending- and deposit-related fees", "存贷款手续费"), ("commissions and other fees", "佣金及其他手续费"),
    ("mortgage fees and related income", "房贷手续费及相关收入"), ("gross charge-offs", "核销总额"),
    ("retained loans|loans retained", "自留贷款"),
    # 保险
    ("premiums written", "承保保费"),
    ("premiums earned", "已赚保费"),
    ("losses and (?:lae|loss adjustment expenses)", "赔付和理赔费用"),
    ("underwriting expenses", "承保费用"),
    ("pre-tax underwriting earnings", "税前承保利润"),
)
_LABEL_RULES = tuple((re.compile(rf"(?:{pattern})", re.I), zh) for pattern, zh in _LABELS)
_MARKS = re.compile(r"[⁰¹²³⁴-⁹⁽⁾ᵃ-ᶻ*†‡]+|\s*\((?:\d{1,2}|[a-z])\)(?=\s*$)")
_LESS = re.compile(r"(?:less|add|plus):? (?=\S)", re.I)  # 「Less: accumulated depreciation」认的是累计折旧

# 年报、季报的几大章，在段落的标题上直接写中文：英文章名一长就把小标题挤掉了。
# 附注里的小标题也提到报表：「Reclassifications to Condensed Consolidated Statements of Operations」。
# 摩根大通有一节叫「Consolidated balance sheets analysis」，是管理层讨论。
_NOT_ITSELF = (r"(?!.*\b(?:disaggregation|reclassif\w+|reconciliation|details?|components?|information|analysis)\b"
               r"|.*\bchanges$)")
_CHAPTERS: tuple[tuple[re.Pattern, str], ...] = tuple((re.compile(pattern, re.I), zh) for pattern, zh in (
    (r"management[’']s discussion and analysis.*|operating and financial reviews? and prospects.*", "管理层讨论与分析"),
    (r"(?:our |description of (?:the |our )?)?business(?: descriptions?| overview| and properties)?"
     r"|information on the company", "业务介绍"),
    (r"(?:the |our )?risk factors", "风险因素"),
    (r"(?:unaudited |condensed |consolidated )*financial statements(?: and supplementary data)?(?: \(unaudited\))?"
     r"|financial information", "财务报表"),
    (rf"{_NOT_ITSELF}.*\b(?:balance sheets?|statements? of financial (?:position|condition))\b.*", "资产负债表"),
    (rf"{_NOT_ITSELF}.*\b(?:statements? of cash flows?|cash flows? statements?)\b.*", "现金流量表"),
    (rf"{_NOT_ITSELF}.*\b(?:statements? of comprehensive (?:income|loss|earnings)"
     r"|comprehensive (?:income|loss) statements?)\b.*", "综合收益表"),
    (rf"{_NOT_ITSELF}.*\b(?:statements? of (?:consolidated )?(?:operations|income|earnings|loss|profit or loss)"
     r"|income statements?)\b.*", "利润表"),
    (r"notes? to (?:the )?(?:unaudited |condensed |consolidated )*financial statements.*", "财务报表附注"),
    (r"(?:(?:first|second|third|fourth) quarter|full year|fiscal|q[1-4]|and|\W|(?:20)?\d\d|business|financial"
     r"|key )+highlights?:?", "业绩要点"),
    (r"(?:(?:first|second|third|fourth) quarter|full year|fiscal|year|q[1-4]|and|\W|(?:20)?\d\d|key |unaudited)+"
     r"financial results:?", "业绩说明"),
    (r"reconciliations? of .*(?:gaap|measures).*", "非公认会计准则调整"),
))

_EITHER = "毛利、毛利率"  # gross margin 两样都叫，看后面写的是金额还是百分数（_margins）
# 说明文字里头一次出现就在后面跟上中文。空的是不配的：和要配的词写得一样，讲的是另一回事。先写的先算。
_TERMS: tuple[tuple[str, str], ...] = (
    # 写得一样、意思不同的，占住位置不配
    (r"(?:accounting|authoritative|interpretive|FASB|SEC|new|this|the) guidance|App Stores?|Play Store", ""),
    (r"board members?|membership interests?|policy acquisition", ""),
    (r"merchant deposits?", "商家保证金"),
    (r"(?:customer|user|member|subscriber) acquisition", "获客"),
    (r"content acquisition", "内容采购"),
    (r"card sales volumes?", "刷卡消费额"),
    # 利润表
    (r"(?:net )?(?:income|earnings|loss)(?: \(loss\))? per (?:diluted |basic |common )*(?:share|ADS)|(?-i:EPS)",
     "每股收益"),
    (r"costs? of (?:net )?(?:revenues?|sales|goods sold|products sold)|merchandise costs", "营业成本"),
    (r"deferred (?:income )?tax(?:es)?", "递延所得税"),
    (r"(?:deferred|unearned) (?:revenues?|income)", "递延收入"),
    (r"subscription (?:revenues?|fees)|membership fees?", "会员费收入"),
    (r"(?:online )?(?:advertising|marketing services) revenues?|online marketing services(?: and others)?", "广告收入"),
    (r"net revenues?|revenues?|net sales|total sales", "收入"),
    (r"gross (?:profit )?margin (?:percentage|rate)s?|gross margin as a percentage", "毛利率"),
    (r"gross margins?", _EITHER),
    (r"gross profits?", "毛利"),
    (r"operating margins?", "经营利润率"),
    (r"operating leverage", "经营杠杆"),
    (r"(?:adjusted )?operating (?:income|profit|earnings)|(?:income|profit) from operations", "经营利润"),
    (r"operating loss(?:es)?|loss(?:es)? from operations", "经营亏损"),
    (r"net interest income", "净利息收入"),
    (r"net (?:profit |income )margins?", "净利率"),
    (r"net (?:income|profits?|earnings)", "净利润"),
    (r"net loss(?:es)?", "净亏损"),
    (r"selling, general and administrative(?: expenses?)?|SG&A(?: expenses?)?", "销售及管理费用"),
    (r"(?:sales|selling) and (?:marketing|distribution)(?: expenses?)?|marketing expenses?", "销售与营销费用"),
    (r"general and administrative(?: expenses?)?|administrative expenses?", "管理费用"),
    (r"(?:research and development|R&D|product development) (?:expenses?|costs?|spending)", "研发费用"),
    (r"research and development|R&D", "研发"),
    (r"operating expenses|costs and expenses", "经营费用"),
    (r"(?:share|stock|equity)-based compensation", "股权激励"),
    (r"depreciation(?: expenses?)?,? (?:depletion )?and amorti[sz]ation", "折旧与摊销"),
    (r"depreciation", "折旧"),
    (r"amorti[sz]ation", "摊销"),
    (r"impairments?|write-?downs?", "减值"),
    (r"restructuring", "重组"),
    (r"effective tax rate|tax rate", "税率"),
    (r"income tax(?:es)?", "所得税"),
    # 资产负债和现金
    (r"(?:ad|advertising|impression) inventory", "广告位"),
    (r"inventory turnover", "存货周转"),
    (r"days of inventory|inventory days", "存货周转天数"),
    (r"inventor(?:y|ies)", "存货"),
    (r"(?:accounts|trade) receivables?", "应收账款"),
    (r"(?:accounts|trade) payables?", "应付账款"),
    (r"contract liabilit(?:y|ies)", "合同负债"),
    (r"remaining performance obligations?|(?-i:RPO)|backlog", "在手订单"),
    (r"purchase (?:commitments|obligations)", "采购承诺"),
    (r"cash and cash equivalents", "现金"),
    (r"free cash flows?", "自由现金流"),
    (r"(?:cash (?:provided|generated|used|flows?)[^.;:]{0,20} )?operating activities|operating cash flows?",
     "经营活动现金流"),
    (r"capital expenditures?|purchases? of property(?:(?:, plant)?,? and equipment)?", "资本开支"),
    (r"working capital", "营运资金"),
    (r"repurchas(?:e|ed|es|ing)|buy-?backs?", "回购"),
    (r"dividends?", "股息、分红"),
    (r"goodwill", "商誉"),
    (r"total assets", "总资产"),
    (r"total liabilities", "总负债"),
    (r"(?:share|stock)holders[’'] equity|total equity", "股东权益"),
    (r"borrowings", "借款"),
    (r"(?:long-term|term|short-term|total) debt|notes payable|(?:convertible|senior|fixed-rate) notes", "债务"),
    (r"short-term investments?", "短期投资"),
    (r"marketable securities", "有价证券"),
    # 分母各不一样，一句里常连着写：摩根大通「ROE of 17% and ROTCE of 20%」。
    (r"returns? on (?:average )?tangible (?:common )?(?:(?:stock|share|shareown)[a-z]*[’'] )?equity|(?-i:ROTCE)",
     "有形净资产收益率"),
    (r"returns? on (?:average )?(?:common )?(?:(?:stock|share|shareown)[a-z]*[’'] )?equity|(?-i:ROE)", "净资产收益率"),
    (r"returns? on (?:(?:average|the|our|that) )?invested capital|(?-i:ROIC)", "投入资本回报率"),
    (r"returns? on capital", "资本回报率"),
    (r"returns? on (?:average )?(?:total )?assets|(?-i:ROA)", "总资产收益率"),
    (r"returns? on investments?|(?-i:ROI)", "投资回报率"),
    # 生意
    (r"Greater China", "大中华区"),
    (r"China|Chinese", "中国"),
    (r"(?:same|comparable)[- ](?:store|warehouse|club) sales|comparable (?:store )?sales", "同店销售"),
    (r"(?:net )?new (?:stores|warehouses|clubs|restaurants)|(?:store|warehouse|club) openings?", "新开门店"),
    (r"(?:retail |company-operated |licensed |our |existing )?stores(?! online)", "门店"),
    # 开市客把店叫「warehouse」。拼多多的「regional warehouses」、谷歌的「data warehouses」、摩根大通的
    # 「warehouse loans」都不是店。
    (r"membership(?:-only)? warehouses?(?: clubs?)?", "会员制仓储门店"),
    (r"(?:our|new|existing|comparable|remodeled|relocated|additional|closed|\d+) warehouses"
     r"|warehouses(?= (?:worldwide|opened|in operation|operated)\b)"
     r"|warehouse (?:clubs?|operati(?:ng|ons?)|openings?|counts?|sales|ancillary|locations?|formats?)", "仓储门店"),
    (r"membership (?:renewal|retention) rates?|renewal rates?", "续费率"),
    (r"(?:paid|Prime|paying) (?:members|memberships?)|average paying memberships?", "付费会员"),
    (r"memberships?", "会员"),
    (r"cardholders?", "持卡人"),
    (r"subscribers?|subscriptions?", "订阅"),
    (r"average revenue per (?:user|person|membership|member)|(?-i:ARPU|ARPP)", "单用户收入"),
    (r"(?:daily |monthly )?active (?:users?|people)|(?-i:MAUs?|DAUs?|DAP)", "活跃用户"),
    (r"active (?:buyers?|customers?)", "活跃买家"),
    (r"merchants?|third-party sellers?", "商家"),
    (r"ad impressions?", "广告展示量"),
    (r"(?:average )?price per ad|cost[- ]per[- ]click", "广告单价"),
    (r"advertising|advertisers?|(?-i:ads)", "广告"),
    (r"traffic acquisition costs?|(?-i:TAC)", "流量获取成本"),
    (r"(?:customer|store|comparable|warehouse|shopping) traffic|shopping frequency"
     r"|(?<!observable )comparable transactions", "客流"),
    (r"average ticket", "客单价"),
    (r"private[- ]labels?|private brands?|Kirkland Signature", "自有品牌"),
    (r"e-?commerce|digitally-enabled|online (?:sales|stores)", "电商"),
    (r"(?-i:GMV)|gross merchandise (?:value|volume)", "成交额"),
    (r"transaction services", "交易服务"),
    (r"commissions|commission (?:rates?|fees|revenues?)", "佣金"),
    (r"fulfil?lment", "履约"),
    (r"shipping|logistics", "物流"),
    (r"cloud", "云"),
    (r"artificial intelligence|(?-i:AI)", "人工智能"),
    (r"data cent(?:er|re)s?", "数据中心"),
    (r"semiconductors?", "半导体"),
    (r"chips?", "芯片"),
    (r"wafers?", "晶圆"),
    (r"foundry", "晶圆代工"),
    (r"(?:capacity|fab|factory) utili[sz]ation(?: rates?)?|utili[sz]ation rates?"
     r"|utili[sz]ation(?= of (?:our |the )?(?:manufacturing|factor)| of our fabs?\b)", "产能利用率"),
    (r"(?:production|manufacturing|wafer|additional) capacity|capacity expansions?", "产能"),
    (r"export (?:controls?|restrictions?|licen[cs]es?)", "出口管制"),
    (r"smartphones?", "智能手机"),
    (r"(?:vehicle|airplane|aircraft|total|cash|financing|customer|increased|higher|lower|fewer|our) deliveries"
     r"|(?:increase|decrease|growth|decline) in deliveries|production and deliveries", "交付量"),
    (r"vehicles?|automotive", "汽车"),
    (r"energy (?:generation and )?storage", "储能"),
    (r"autonomous driving|self-driving|robotaxis?", "自动驾驶"),
    (r"(?:video )?games?|gaming", "游戏"),
    (r"streaming", "流媒体"),
    (r"content assets", "内容资产"),
    (r"content obligations", "内容采购承诺"),
    (r"content (?:costs|amortization|spend(?:ing)?)", "内容成本"),
    (r"theme parks?|parks and resorts", "主题乐园"),
    (r"licensing", "授权"),
    (r"royalt(?:y|ies)", "特许权使用费"),
    (r"franchis(?:e|ees?|ing)", "加盟"),
    (r"bottl(?:ers?|ing)", "装瓶商"),
    (r"direct-to-consumer", "直面消费者"),
    (r"wholesale", "批发"),
    (r"unit cases?(?: volume)?|unit sales|sales volumes?|(?:unit )?volume growth", "销量"),
    (r"shipments?", "出货量"),
    (r"average selling prices?|(?-i:ASPs?)", "平均售价"),
    (r"(?:higher|lower|increased?|decreased?|average|raised) (?:selling )?prices"
     r"|price (?:increases?|decreases?|reductions?|cuts?)", "价格"),
    (r"pricing", "定价"),
    (r"(?:product|sales|revenue|segment|favou?rable|unfavou?rable) mix", "产品结构"),
    (r"insurance underwriting|underwriting (?:earnings|gains?|loss(?:es)?|results|profits?)", "承保"),
    (r"reinsurance", "再保险"),
    (r"insurance", "保险"),
    (r"allowance for credit losses|(?:provision for )?credit losses", "信用损失"),
    (r"charge-offs?", "坏账核销"),
    # 预付给供应商的、收客户的、交给法院的也叫「deposits」，前后写着这些的才是存款。
    (r"(?:time|demand|bank|client|consumer|retail|wholesale|structured|average|higher|lower|total|interest-bearing"
     r"|loans and) deposits|deposits(?= (?:(?:in|de)creased|held|in non-U\.S\.|at central banks"
     r"|with (?:[a-z-]+ )?(?:banks|institutions|financial))\b)", "存款"),
    (r"loans?", "贷款"),
    (r"investment banking", "投资银行"),
    (r"assets under management|(?-i:AUM)", "管理资产规模"),
    (r"market share", "市场份额"),
    (r"competition|competitors?|competitive", "竞争"),
    (r"supply chains?", "供应链"),
    (r"suppliers?|vendors?", "供应商"),
    (r"outside (?:of )?the (?:U\.S\.|United States)|overseas"
     r"|international (?:sales|revenues?|markets?|operations|segment|stores)", "海外"),
    (r"tariffs?", "关税"),
    (r"inflation(?:ary)?", "通胀"),
    (r"foreign (?:exchange|currency)(?: exchange)?(?: rates?)?|exchange rates?", "汇率"),
    (r"interest rates?", "利率"),
    (r"seasonal(?:ity)?", "季节性"),
    (r"acquisitions?", "收购"),
    (r"antitrust", "反垄断"),
    (r"lawsuits?|litigation|legal proceedings", "诉讼"),
    (r"severance|workforce reductions?|headcount reductions?|layoffs?", "裁员"),
    (r"employees?|headcount", "员工"),
    (r"leases?", "租赁"),
    (r"(?:revenue|financial|our|business) (?:outlook|guidance)|outlook", "展望"),
)
_TERM_RULES = tuple(
    (re.compile(rf"(?<![A-Za-z-])(?:{pattern})(?![A-Za-z])", re.I), zh)
    for pattern, zh in _TERMS)
MOST = 8  # 一段最多配这么多个词，多了反而难读


# 同一个行名，在资产负债表的流动、非流动两半里是两样东西：苹果两半都有「Marketable securities」「Term debt」。
_BY_HALF = {
    "有价证券": ("短期投资", "长期有价证券"), "投资": ("短期投资", "长期投资"), "长期债务": ("短期债务", "长期债务"),
    "其他资产": ("其他流动资产", "其他非流动资产"), "其他负债": ("其他流动负债", "其他非流动负债"),
}
_HALF = re.compile(r"\W*(total )?(?:(non-?)?current|(long-term)) (?:assets|liabilities)\b", re.I)
_NEITHER_HALF = re.compile(
    r"\W*(?:total )?(?:(?:assets|liabilities)\b(?! held)|(?:(?:share|stock)holders[’'] )?equity\b)", re.I)


def half_below(label: str, half: int | None, *, titled: bool) -> int | None:
    """看过这一行，往下的行在资产负债表的哪一半：0 是流动，1 是非流动，None 是看不出、不在这张表里。美股的表多半不写
    「Non-current assets」，过了「Total current assets」就是。titled 是这一行没有数，是个小标题。"""
    if found := _HALF.match(label):
        later = bool(found[2] or found[3])
        return int(later) if titled and not found[1] else None if later else 1
    return None if _NEITHER_HALF.match(label) else half


def label_zh(label: str, group: str = "", half: int | None = None) -> str:
    """表的行名、小标题的中文，认不出是空的。group 是它上面没有数的那一行：「Basic」是每股收益还是股数，看它。
    half 是它在资产负债表的哪一半（half_below）。"""
    text = " ".join(_MARKS.sub(" ", label).split()).strip(" :：.-–—•·")
    if not text or re.search(r"[一-鿿]", text):
        return ""
    if less := _LESS.match(text):
        text = text[less.end():]
    if kind := {"basic": "基本", "diluted": "摊薄"}.get(text.lower()):
        # 「Shares used in computing earnings per share:」下面是股数，「Earnings per share:」下面是每股收益。
        if re.match(r"\W*(?:weighted|average|shares|number of|common shares)\b", group, re.I):
            return kind + "股数"
        return kind + ("每股收益" if re.search(r"\bper\b", group, re.I) else "")
    if found := _label(text):
        if found == "少数股东权益" and (whose := re.search(r"comprehensive|income|loss|profit", group, re.I)):
            # 台积电的利润表最底下：「Net income (loss) attributable to:」底下一行「Non-controlling interests」。
            return "归属少数股东的综合损益" if whose[0].lower() == "comprehensive" else "少数股东损益"
        return _BY_HALF[found][half] if half is not None and found in _BY_HALF else found
    total = re.fullmatch(r"total,? (.+)", text, re.I)
    if total and (found := _label(total[1])):
        return found + "合计"
    # 「Total property and equipment, net」「Property and equipment, net of accumulated depreciation of $127,208」。
    net = re.fullmatch(r"(?:total )?(.+?)(?:,| [-–—]) net(?: of (?:accumulated|allowances?)\b.*)?", text, re.I)
    if net and (found := _label(net[1])):
        return found + "净额"
    return ""


# 「Net (loss)/ income」「Operating profit/ (loss)」：盈亏都列着的，按赚的那个词认。
_OR_LOSS = re.compile(r"\s*/\s*\(loss(?:es)?\)|\(loss(?:es)?\)\s*/\s*", re.I)


# 「Costs of revenues (including services received from related parties of RMB6,031,719 …)」：括号里是说明。
_INCLUDING = re.compile(r"\s*\(including\b.*\)$", re.I)


# 列名写的是变动的：底下的百分数是涨了多少，不是占收入多少。
_MOVED = re.compile(r"change|increase|growth|\bvs\b|versus|better|year[\s-]+over", re.I)
_RATES = {"毛利": "毛利率", "毛利合计": "毛利率", "经营利润": "经营利润率", "净利润": "净利率"}


def rate_zh(zh: str, group: str, cells: Iterable[tuple[str, str]]) -> str:
    """「Gross margin：42.8%」是毛利率，「Gross margin：62,559」是毛利。zh 是行名配的中文，group 是表名和上面最近一行
    小标题，cells 是这一行的（列名, 数）。"""
    values = [value for name, value in cells if re.search(r"\d", value) and not _MOVED.search(name)]
    if zh in _RATES and values and all("%" in value for value in values) and not _MOVED.search(group):
        return _RATES[zh]
    return zh


# 「Purchases of property and equipment (as a percentage of revenue)」：占收入的几成，不是多少钱。
_SHARE_OF = re.compile(r"\bas an? (?:percentage|percent|%) of\b", re.I)


def _label(text: str) -> str:
    text = " ".join(_OR_LOSS.sub(" ", _INCLUDING.sub("", text.replace("'", "’"))).split())
    found = next((zh for rule, zh in _LABEL_RULES if rule.fullmatch(text)), "")
    return found if found.endswith(("率", "比例")) or not _SHARE_OF.search(text) else ""


_MONTHS = {name[:3]: number for number, name in enumerate(
    "january february march april may june july august september october november december".split(), 1)}
_MONTH = (r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?"
          r"|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b\.?")
_DATE = re.compile(rf"{_MONTH}\s*(\d{{1,2}})\s*,?\s*((?:19|20)\d\d)\b", re.I)
_DAY = re.compile(rf"{_MONTH}\s*(\d{{1,2}})\b,?", re.I)
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50}
_ONES = {name: number for number, name in enumerate(
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen".split(), 1)}
_COUNT = rf"(?:(?:{'|'.join(_TENS)})[\s-]+)?(?:{'|'.join(_ONES)})|\d{{1,2}}"
_LONG = re.compile(
    rf"(?:\bfor\s+(?:the\s+)?)?(?:\bfirst\s+(?=\S+\s+months\s+ended))?"
    rf"\b(?:({_COUNT})[\s-]+(?:fiscal\s+)?(months?|weeks?|quarters)|(?:fiscal\s+)?(quarter|years?))"
    r"(?:\s+(?:period\s+)?ended)?\b(?:\s+on)?", re.I)
_MONTHS_ZH = {2: "两", 3: "三", 6: "六", 9: "九", 12: "十二"}
_SIDES = (("RMB", "人民币"), ("US$", "美元"), ("USD", "美元"), ("NT$", "新台币"), ("HK$", "港元"))
# 「RMB million」「US$’000」
_SIDE_UNIT = re.compile(r"(RMB|US\$|USD|NT\$|HK\$)\s*(?:([’']000)|(thousand|million|billion)s?\b)", re.I)
_QUARTERS = {"first": "一", "second": "二", "third": "三", "fourth": "四", "1": "一", "2": "二", "3": "三", "4": "四"}
_QUARTER = re.compile(  # 「Third Quarter of Fiscal 2026」「Q3 2026」「3Q26」
    r"\b(?:(first|second|third|fourth)\s+quarter|q([1-4])|([1-4])q)(?:\s+of)?[\s,]*(fiscal\s+(?:year\s+)?|fy\s*)?"
    r"[’']?((?:20)?\d\d)\b", re.I)


# 两期相比的：「Q3’26 vs. Q3’25」「YTD’26 vs. YTD’25」「2025 versus 2024」「March 31, 2026 vs. December 31, 2025」。
_ONE = rf"(?:q[1-4]|ytd)\s?[’']?\d\d|{_MONTH}\s*\d{{1,2}},?\s*(?:19|20)\d\d|(?:19|20)\d\d"
_VERSUS = re.compile(
    rf"\b(?P<one>{_ONE})\s+(?:vs\.?|versus|compared\s+(?:to|with))\s+(?P<two>{_ONE})(?![\d,.])", re.I)
_TO_DATE = re.compile(r"\bytd\s?[’']?(\d\d)\b", re.I)


def _quarter_zh(found: re.Match) -> str:
    year = found[5] if len(found[5]) == 4 else "20" + found[5]
    return f"{year}{'财年' if found[4] else '年'}第{_QUARTERS[(found[1] or found[2] or found[3]).lower()]}季度"


def _first_zh(found: re.Match) -> str:
    """「First Nine Months 2026」→「2026年前九个月」，「First Three Quarters」→「前三季度」。"""
    count = {"two": "两", "three": "三", "six": "六", "nine": "九"}[found[1].lower()]
    return f"{found[3] + '年' if found[3] else ''}前{count}{'个月' if found[2].lower() == 'months' else '季度'}"


def _share_zh(found: re.Match) -> str:
    """「As a % of Total Net Revenues」→「占收入%」，「As a % of North America Total Net Revenues」→「占 North America
    收入%」。「Percentage of total wafer revenue」只认得一半，照原样。"""
    if found[1] and not found[1].istitle():
        return found[0]
    return f"占{found[1] and ' ' + found[1]}收入%"


# 列名里认得的几样，一条条换。认不出的（业务、地区的名字）照原样，不拆开译一半。
_CHANGES = tuple((re.compile(rule, re.I), zh) for rule, zh in (
    # 「% Change in NT$ from 2023」。前面已经把 NT$ 换成新台币
    (r"((?:%|\bpercent(?:age)?)?\s*change)\s+in\s+(新台币|美元|人民币)\s+from\s+((?:19|20)\d\d)\b", r"较\3 \1（按\2）"),
    (r"(?:%|\bpercent(?:age)?)\s*(?:increase\s*/?\s*[(]?decrease[)]?|change)"
     r"|\bchange\s*(?:[(]?%[)]?|[(]percent(?:age)?[)])", "变动%"),
    (r"\$\s*change|\bchange\s*[(]?\$[)]?", "变动金额"),
    (r"\bchange in constant dollars\b", "剔除汇率影响的变动"),
    # 「Increase/(decrease) due to change in: Volume」「Change in Unrealized Gains」说的是哪一项变了，照原样。
    (r"\bnet change\b(?!\s+in\b)", "净变动"),
    (r"\bchange\b(?!\s+in\b)", "变动"),
    (r"\byear[\s-]+over[\s-]+year\s+(?=变动)", "同比"),
    (r"\bquarter[\s-]+over[\s-]+quarter\s+(?=变动)", "环比"),
    (r"\bbetter\s*[(]worse[)]", "改善（变差）"),
    (r"\bexcluding currency changes\b", "剔除汇率影响"),
    (r"\bconstant currency(?=\s+变动)", "按不变汇率"),
    (r"\bconstant currency revenues\b", "按不变汇率的收入"),
    (r"\bconstant currency adjustment\b", "汇率调整"),
    (r"\bexchange rate effect\b|\bforeign exchange changes\b", "汇率影响"),
    (r"\bprior year rates\b", "按上年汇率"),
    (r"\bas reported\b|\breported(?=\s+变动)", "报告数"),
    (r"[(]?(?:\bas\s+a\s+)?(?:%|\bpercent(?:age)?)\s+of\s+((?:[a-z&]+\s+){0,3}?)(?:(?:total|net)\s+){0,2}"
     r"(?:sales|revenues?)(?![a-z])[)]?", _share_zh),
    (_QUARTER.pattern, _quarter_zh),
    (r"\b(?:fiscal\s+(?:year\s+)?|fy\s*)((?:19|20)\d\d)\b", r"\1财年"),
    (r"\bfirst\s+(two|three|six|nine)\s+(months|quarters)(?:\s+of)?(?:[\s,]*((?:19|20)\d\d))?\b", _first_zh),
    (r"\bfirst\s+half(?:\s+of)?[\s,]*((?:19|20)\d\d)\b", r"\1年上半年"),
    (r"\bfull[\s-]+year(?:\s+of)?[\s,]*((?:19|20)\d\d)\b", r"\1年全年"),
    (r"\b(first|second|third|fourth)\s+quarter\b", lambda found: f"第{_QUARTERS[found[1].lower()]}季度"),
    (r"\btotal segments\b", "分部合计"),
    # 后面不再跟着英文的：「Total」「North America Total」「Total 变动%」。「Total retained loans」照原样。
    (r"\btotal\b(?=[^a-z]*$)", "合计"),
    (r"^amounts?(?=[^a-z]*$)", "金额"),
    (r"^(合计|金额) ((?:19|20)\d\d)$", r"\2 \1"),
))
_AMOUNT = re.compile(r"(?<=[^A-Za-z])\s+amounts?(?=[ᵃ-ᶻ]*$)", re.I)
# 「变动% 2026较2025 Volume」：变动摆到后面去。「变动% 剔除汇率影响」「变动% 改善（变差）」是一起说的。
_CHANGE_FIRST = re.compile(r"(变动(?:%|金额)?)\s+(?!剔除|改善)(.*[^\W\d⁰-⁾¹²³ᵃ-ᶻ].*)")


def _changes(name: str) -> str:
    said = name
    for rule, zh in _CHANGES:
        said = rule.sub(zh, said)
    said = " ".join(_AMOUNT.sub("", said).split())
    if first := _CHANGE_FIRST.fullmatch(said):
        return first[2] if "变动" in first[2] else f"{first[2]} {first[1]}"
    return said


def _period_zh(one: str) -> str:
    """「Q3’26」「YTD’26」「December 31, 2025」「2025」里的一个。"""
    if day := _DATE.search(one):
        return f"{day[3]}年{_MONTHS[day[1][:3].lower()]}月{int(day[2])}日"
    if to_date := _TO_DATE.search(one):
        return f"20{to_date[1]}年初至今"
    quarter = _QUARTER.search(one)
    return _quarter_zh(quarter) if quarter else one


def _length_zh(count: str, unit: str) -> str:
    """「Three」「months」→「三个月」，「thirty-nine」「weeks」→「39周」，「Two」「quarters」→「两个季度」。"""
    tens, _, ones = count.lower().rpartition("-" if "-" in count else " ")
    number = int(ones) if ones.isdigit() else _TENS.get(tens.strip(), 0) + _ONES[ones]
    if unit.lower().startswith("w"):
        return f"{number}周"
    return f"{_MONTHS_ZH.get(number, number)}个{'月' if unit.lower().startswith('m') else '季度'}"


_YEAR = re.compile(r"(?<![\d,.$])(?:19|20)\d\d(?![\d,.%])")


def _with_length(name: str, corner: str) -> str:
    """多长一段只写在表头第一格的（「Years Ended」「Three Months Ended March 31,」），接到列名的日期、年份前面。
    「As of or for the year ended」底下有的是某一天的数，不接。"""
    long = _LONG.search(corner)
    if long is None or not re.search(r"\bended\b", long[0], re.I) or re.search(r"\bas of\b", corner, re.I):
        return name
    if _LONG.search(name) or _QUARTER.search(name) or len(_YEAR.findall(name)) != 1:
        return name
    if _DATE.search(name):
        return f"{long[0]} {name}"
    day = _DAY.search(corner)
    return _YEAR.sub(f"{long[0]} {day[1]} {day[2]}, \\g<0>", name) if day and not _DAY.search(name) else name


def column_zh(name: str, corner: str = "") -> str:
    """「Three Months Ended June 27, 2026」→「2026年6月27日止三个月」，「Three Months Ended June 30, % Change」→
    「6月30日止三个月 变动%」。认不出来的照原样。corner 是表头第一格。"""
    name = _VERSUS.sub(
        lambda found: f"{_period_zh(found['one'])}较{_period_zh(found['two'])}", _with_length(name, corner))
    dates = _DATE.findall(name)
    if len(dates) > 1:
        return name
    day = None if dates else _DAY.search(name)
    if not dates and (day is None or _LONG.search(name) is None):
        long = _LONG.match(name)
        if long is None or not (long[1] or long[0].lower().endswith("ended")) or _changes(name) == name:
            return _changes(name)
        lasted = _length_zh(long[1], long[2]) if long[1] else "季度" if long[3].lower() == "quarter" else "年度"
        return lasted + _changes(name[long.end():]).strip()
    if dates:
        month, number, year = dates[0]
        until, rest = f"{year}年", _DATE.sub(" ", name)
    else:
        month, number = day.groups()
        until, rest = "", name[:day.start()] + " " + name[day.end():]
    until += f"{_MONTHS[month[:3].lower()]}月{int(number)}日"
    if long := _LONG.search(rest):
        count, unit, whole = long.groups()
        if whole:
            until += "止季度" if whole.lower().startswith("q") else "止年度"
        else:
            until += f"止{_length_zh(count, unit)}"
        rest = rest[:long.start()] + rest[long.end():]
    rest = re.sub(r"\b(?:as (?:of|at)(?: or)?|at)\b|[(（]?\b(?:un)?audited\b[)）]?", " ", rest, flags=re.I).strip(" ,")
    rest = _SIDE_UNIT.sub(lambda found: unit_zh(f"in {found[3] or 'thousands'}", found[1]), rest)
    for sign, zh in _SIDES:
        rest = rest.replace(sign, zh)
    rest = _changes(rest)
    return " ".join([until, *(rest.split() if rest != "金额" else ())])


_SCALES = {"thousand": "千", "million": "百万", "billion": "十亿"}
_SCALE = re.compile(  # 「in millions」「in thousands of RMB」「Unit: NT$ million」「HK$ millions」
    r"(?:\bin\s+(?:[\w.$]+\s+){0,4}?|\bunits?:\s*(?:[\w.$€]+\s+){0,3}?|(?:\bRMB|\b(?:DKK|CHF|SEK)|[$€£])\s*)"
    r"(thousand|million|billion)s?\b", re.I)
_MONEY = tuple((re.compile(sign, re.I), form) for sign, form in (  # 「HK$」里也有「$」，美元最后认
    (r"RMB|Renminbi", "人民币{}元"), (r"NT\$|New Taiwan", "{}新台币"), (r"HK\$|\bHKD\b|Hong Kong dollars?", "{}港元"),
    (r"€|\beuros?\b", "{}欧元"), (r"£|\bGBP\b|pounds? sterling", "{}英镑"), (r"\byen\b|\bJPY\b", "{}日元"),
    (r"\bCHF\b|Swiss francs?", "{}瑞士法郎"), (r"\bDKK\b|Danish kron", "{}丹麦克朗"), (r"\bSEK\b", "{}瑞典克朗"),
    (r"\bC\$|\bCAD\b|Canadian dollars?", "{}加元"), (r"\bA\$|\bAUD\b|Australian dollars?", "{}澳元"),
    (r"\bS\$|\bSGD\b|Singapore dollars?", "{}新加坡元"), (r"\bR\$|\bBRL\b|\breais\b", "{}雷亚尔"),
    (r"\$|\bdollars?\b|\bUSD\b", "{}美元"),
))


def unit_zh(caption: str, cells: str) -> str:
    """「(In millions, except per-share amounts)」→「百万美元」。cells 是表里的字，币种多半写在头一行的数上；
    说明和表里都没写币种的是数量，写「以百万计」。没写按多少列的是空的。"""
    scale = _SCALE.search(caption)
    if scale is None:
        return ""
    many = _SCALES[scale[1].lower()]
    shares = re.search(r"\bshares\s+$", caption[:scale.start()], re.I)
    if shares and not any(sign.search(caption) for sign, _form in _MONEY):
        return f"以{many}股计"  # 「Shares in thousands」：表里的「$」是每股的价钱
    money = next((form for said in (caption, cells) for sign, form in _MONEY if sign.search(said)), "")
    return money.format(many) if money else f"以{many}计"


def chapter_zh(title: str) -> str:
    """年报、季报几大章的中文，不是这几章的是空的。"""
    title = re.sub(r"[\s.(—–-]*(?:\bunaudited\)?)?$", "", title.strip(), flags=re.I)
    return next((zh for rule, zh in _CHAPTERS if rule.fullmatch(title)), "")


_NOTE = re.compile(r"(?<=[!-~’”®™])〔[一-鿿、]{1,20}〕|^〔[^〔〕：]{1,24}〕：", re.M)


# 「Gross margin increased 150 basis points to 57.1%」说的是毛利率，「Gross margin increased $8.9 billion or 17%」是
# 毛利：看同一句里后面先写的是百分数还是金额。「Revenue, gross margin, and operating income included …」是一串，看不出。
_THEN = re.compile(
    r"(?!,)(?:[^.;$€%\n]|\.(?=\d)){0,140}?(?:(?P<rate>\d\s?%|\d (?:basis|percentage) points)|[$€]\s?\d)")


def _margins(text: str) -> str:
    """这一段里的 gross margin 是「毛利率」还是「毛利」。看不出、两样都有的，两个都写上。"""
    said = re.finditer(r"\bgross margins?\b(?! (?:percent|rate))", text, re.I)
    then = [_THEN.match(text, found.end()) for found in said]
    kinds = {"毛利率" if found["rate"] else "毛利" for found in then if found}
    return kinds.pop() if len(kinds) == 1 else _EITHER


def annotated(text: str) -> str:
    """一段里的说明文字，常用的科目和指标头一次出现时后面跟上中文：「net sales〔收入〕 increased」。表的行名里
    已经写着的不再写。一处只认最长的那个词：「cost of sales」配营业成本，里面的 sales 不另配。"""
    prose, known, at = [], [], 0
    for line in text.split("\n"):
        if line.startswith(("（", "〔")) or "：" in line or "；" in line:
            known.append(line)
        else:
            prose.append((at, at + len(line)))
        at += len(line) + 1
    said = "\n".join(known)
    spots = sorted(
        ((match.start(), -match.end(), order) for order, (rule, _zh) in enumerate(_TERM_RULES)
         for match in rule.finditer(text)))
    found: dict[str, tuple[int, int]] = {}  # 中文 → (排第几, 写在哪里)
    covered = 0
    for start, end, order in spots:
        if start < covered:
            continue
        covered = -end
        zh = _TERM_RULES[order][1]
        if zh == _EITHER:
            zh = _margins(text)
        if zh and zh not in found and zh not in said and any(a <= start < b for a, b in prose):
            found[zh] = (order, -end)
    kept = sorted(found, key=found.get)[:MOST]
    for zh in sorted(kept, key=lambda word: -found[word][1]):
        end = found[zh][1]
        text = f"{text[:end]}〔{zh}〕{text[end:]}"
    return text


# 一章开头写着「(amounts in millions, except per share …)」，后面正文里的金额就只写数：「revenue increased 6% to
# $1,412」。单看这一句差一百万倍。写「tabular amounts」「amounts in tables」的只管表。
_DECLARED = re.compile(
    r"\((?![^()]{0,60}\btab(?:ular|les?)\b)[^()]{0,60}\b(?:amounts?|dollars?|figures|RMB)\b[^()]{0,30}?\bin\s+"
    r"(thousand|million|billion)s\b", re.I)
_SIGN = r"(?:US|HK|NT|[CAS])?\$|RMB|[€£]"
# 自己写着 million 的、每股的价钱、带两位小数的不算。
_ONLY_A_NUMBER = re.compile(
    rf"({_SIGN})\s?(\d{{1,3}}(?:,\d{{3}})*+(?:\.\d)?)(?![\d,.]*\d)"
    r"(?!\s?(?:〔|%|/|thousand|million|billion|trillion|[KMB]\b))"
    rf"(?!(?:\s(?:to|and|or)\s(?:{_SIGN})\s?[\d.,]*\d)?\s(?:per\b|a\s(?:share|unit|month|year)\b|an\shour\b|each\b))",
    re.I)
# 整几十万往上的（「$250,000」「US$1,000,000,000」）多半是照全数写的，看不出，不配。
_WHOLE = re.compile(r"\d{3}(?:,000)+|\d{1,3}(?:,\d{3})*(?:,000){2,}")
# 年费、单价也不是：「annual fees … from $60 to $65」「an average price of $85」。
_A_PRICE = re.compile(
    r"\b(?:price|wage)s?\b(?: per \w+)? (?:of|from|to|at|was|were|is|by) (?:approximately |about )?$"
    r"|\b(?:annual|monthly|membership)\b[^.;]{0,40}\bfees?\b(?! revenue)[^.;]{0,80}$", re.I)
# 整数的门槛、面值也说不准：「customers with more than $10,000 in ARR」「a stated value of $1,000」「for each $1,000」。
_A_LINE = re.compile(
    r"\b(?:(?:more|greater|less|fewer) than|at least|up to|per|each|dividing"
    r"|(?:in excess|(?:stated|par|face) value|preference|denominations|an average) of) $", re.I)


def declared(text: str) -> str:
    """这一行说后面的金额都以多少计：thousand、million、billion。没说的是空的。"""
    found = _DECLARED.search(text)
    return found[1].lower() if found else ""


def scaled(text: str, scale: str) -> str:
    """正文里只写了数的金额，后面跟上单位：「increased 6% to $1,412〔百万美元〕」。"""
    def with_unit(found: re.Match) -> str:
        sign, number = found.groups()
        before = text[max(0, found.start() - 130):found.start()]
        if (number == "0" or _WHOLE.fullmatch(number) or number.endswith("000") and _A_LINE.search(before)
                or "," not in number and _A_PRICE.search(before)):
            return found[0]
        return f"{found[0]}〔{unit_zh(f'in {scale}s', sign)}〕"

    return _ONLY_A_NUMBER.sub(with_unit, text)


_UNIT_NOTE = re.compile(r"(?<=\d)〔(?:人民币)?(千|百万|十亿)[^〔〕]{1,8}〕")
_IN_ENGLISH = {zh: word for word, zh in _SCALES.items()}


def spelled_out(text: str) -> str:
    """「$1,412〔百万美元〕」写成「$1,412 million」，核数用。"""
    return _UNIT_NOTE.sub(lambda found: f" {_IN_ENGLISH[found[1]]}", text)


def as_filed(text: str) -> str:
    """去掉配的中文，还原成官方的原字：核对引语、摘原话用。"""
    return _NOTE.sub("", text) if "〔" in text else text


def apart(text: str) -> tuple[str, list[tuple[int, str]]]:
    """(官方的原字, 配的中文各跟在第几个字后面)。"""
    plain, notes, at = "", [], 0
    for note in _NOTE.finditer(text):
        plain += text[at:note.start()]
        notes.append((len(plain), note[0]))
        at = note.end()
    return plain + text[at:], notes
