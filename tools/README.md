# 复用已有Mosquitto

本目录不随Git包含二进制。团队成员继续使用自己已有的Mosquitto。
程序优先使用统一配置的tools/mosquitto，其次识别PATH、MOSQUITTO_DIR和常见C/D/E盘安装。
其他安装位置在本机.env填写EV_MOSQUITTO_DIR=E:/Mosquitto。
setup_project.cmd只检查已有程序，不重新安装、不注册服务。
官方来源：https://mosquitto.org/download/
