import requests
import time
from datetime import datetime
import logging

# 配置基础日志，方便长期运行查错
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

# ================= 1. 配置驱动 =================
STOCKS_CONFIG = [
    {"code": "sh600307", "name": "酒钢宏兴", "buy": 2.09, "sell": 2.15},
    {"code": "sz000001", "name": "平安银行", "buy": 11.50, "sell": 12.80},
    {"code": "sh600036", "name": "招商银行", "buy": 30.00, "sell": 35.00},
]

GLOBAL_SETTING = {
    "BARK_KEY": "kf6iUkHU2JjNZmet3nQyfm",
    "WECOM_WEBHOOK": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=068d6ee9-d001-45d9-90d4-742aca4397d3",
    "CHECK_INTERVAL": 2.0,
    "ALERT_COOLDOWN": 300,
    "MAX_RETRIES": 3,  # 最大重试次数
    "RETRY_DELAY": 5  # 基础重试延迟
}


# ==============================================

class MultiStockMonitor:
    def __init__(self, stocks, setting):
        self.stocks = stocks
        self.setting = setting
        self.status = {s['code']: {"last_price": 0, "last_alert": 0} for s in stocks}
        self.last_open_notice_date = ""

    def notify(self, title, content):
        """具备容错能力的通知系统"""
        print(f"\n📢 [推送告知] {title}: {content}")

        # 企微推送
        wecom_payload = {
            "msgtype": "markdown",
            "markdown": {"content": f"## {title}\n> {content}"}
        }
        try:
            # 增加超时限制，防止通知接口挂起导致主程序卡死
            requests.post(self.setting["WECOM_WEBHOOK"], json=wecom_payload, timeout=5)
        except Exception as e:
            logging.error(f"企微推送失败: {e}")

        # Bark推送
        bark_url = f"https://api.day.app/{self.setting['BARK_KEY']}"
        try:
            requests.get(bark_url, params={"title": title, "body": content, "sound": "glass"}, timeout=5)
        except Exception as e:
            logging.error(f"Bark推送失败: {e}")

    def get_realtime_data(self, code):
        """
        具备自愈能力的抓取逻辑：
        1. 错误重试 2. 异常捕获 3. 数据完整性检查
        """
        for attempt in range(self.setting["MAX_RETRIES"]):  # 容错入口：用有限次数重试来对抗“瞬时失败”（抖动/偶发超时/临时网络中断），避免一次失败就影响监控准确性
            try:  # 只要本次尝试成功返回数据，就会直接 return 结束；失败则由 except 接管并决定是否退避重试
                url = f"http://qt.gtimg.cn/q={code}"  # 将股票代码拼到数据源 URL；把“变化点”集中在 code 上，便于日志定位是哪只标的失败
                res = requests.get(url, timeout=3)  # 关键容错：设置超时，防止对方接口卡住导致主循环“挂死”；超时会抛 RequestException 进入 except
                res.encoding = 'gbk'  # 容错解析：该接口常见为 GBK 编码；提前指定避免中文乱码/解析异常导致误判（否则 split 后字段可能异常）

                if res.status_code != 200:
                    raise Exception(f"HTTP 状态码错误: {res.status_code}")

                parts = res.text.split('~')
                # 健壮性检查：确保解析出的字段足够多
                if len(parts) > 3:
                    return float(parts[3])
                else:
                    raise ValueError("API 返回数据格式不完整")

            except (requests.exceptions.RequestException, ValueError) as e:
                wait_time = self.setting["RETRY_DELAY"] * (2 ** attempt)  # 指数退避：连续失败时快速拉开重试间隔，减少频繁重试造成的雪崩/限流冲突，给网络与对端服务恢复窗口
                logging.warning(f"获取 {code} 失败 (尝试 {attempt + 1}/{self.setting['MAX_RETRIES']}): {e}")
                if attempt < self.setting["MAX_RETRIES"] - 1:
                    time.sleep(wait_time)  # 失败后稍作休息再重试
                else:
                    logging.error(f"{code} 最终抓取失败，跳过本次循环")
        return None

    def is_trade_time(self):
        """交易时间判断"""
        now = datetime.now()
        if now.weekday() >= 5: return False
        curr = now.hour * 100 + now.minute
        return (930 <= curr <= 1130) or (1300 <= curr <= 1500)

    def start(self):
        logging.info(f"🚀 系统启动，当前监控标的数量: {len(self.stocks)}")

        while True:
            try:
                # 每一轮循环包裹在 try 里，确保任何意料之外的错误不会让整个程序崩溃（守护进程思维）
                now = datetime.now()
                today_str = now.strftime('%Y-%m-%d')

                if self.is_trade_time():
                    if self.last_open_notice_date != today_str:
                        self.notify("系统提醒", f"今日监控已就绪：{len(self.stocks)}只标的")
                        self.last_open_notice_date = today_str

                    for stock in self.stocks:
                        code = stock['code']
                        name = stock['name']

                        # 单只股票报错不应影响下一只（故障隔离）
                        price = self.get_realtime_data(code)

                        if price:
                            if price != self.status[code]["last_price"]:
                                print(f"\r🔍 实时监测: {name} | 价格: {price} | 时间: {now.strftime('%H:%M:%S')}",
                                      end="")
                                self.status[code]["last_price"] = price

                            curr_ts = time.time()
                            if (price <= stock['buy'] or price >= stock['sell']):
                                if curr_ts - self.status[code]["last_alert"] > self.setting["ALERT_COOLDOWN"]:
                                    action = "🔴 止盈" if price >= stock['sell'] else "🟢 抄底"
                                    msg = f"【{name}】当前价 {price}，触碰{action}阈值！"
                                    self.notify("股价预警 ⚠️", msg)
                                    self.status[code]["last_alert"] = curr_ts

                    time.sleep(self.setting["CHECK_INTERVAL"])
                else:
                    print(f"\r💤 休市时段 ({now.strftime('%H:%M:%S')})", end="")
                    time.sleep(30)

            except Exception as e:
                # 这就是主循环的“自愈”点：捕获所有未知错误，记录日志，并等待后继续运行
                logging.critical(f"程序核心逻辑发生未知崩溃: {e}")
                time.sleep(10)  # 崩溃后等待10秒自动重启逻辑


if __name__ == "__main__":
    monitor = MultiStockMonitor(STOCKS_CONFIG, GLOBAL_SETTING)
    monitor.start()