# Preread（先读）· 英文阅读生词助手

读之前先学生词，再读带标注的原文；所有词条与复习进度保存在 `data/vocab.db`。

## 安装（一次）
```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt
.venv/Scripts/python -m spacy download en_core_web_sm
.venv/Scripts/python scripts/build_ecdict.py      # 下载并构建离线词典
```

## 日常使用
1. `.venv/Scripts/python -m app.cli serve`，打开 http://127.0.0.1:8765
2. 添加文章（PDF / Word / md / txt / 图片，或粘贴网页网址）→ 勾选不会的词 → 提交
3. 提交后 AI 生成讲解，约一分钟（图片/扫描件要先点「识别文字」）。默认用 ChatGPT 订阅额度，先到「设置」页登录；也可以在那里换成 Claude 或换模型
4. 回网页：预习 → 阅读 → 读完了 → 删除文章
5. 每天到「复习」页复习

## 多用户
1. 主人先设密码：`.venv/Scripts/python -m app.cli set-password`，用户名固定是 `preread`
2. 加一个人：`.venv/Scripts/python -m app.cli add-user alice`（小写字母、数字、`_`、`-`），然后重启服务
3. 每个人的词库和文章互相看不到，数据在 `users/<用户名>/`；各自在「设置」页登录自己的 ChatGPT

## 备份
`.venv/Scripts/python -m app.cli backup <路径>`（安全备份，服务运行时也可用；只含主人的词库，服务器上的 `deploy/backup.sh` 会备份所有人）。
只有在服务已停止时，才可以直接复制 `data/vocab.db`。

## 测试
`.venv/Scripts/python -m pytest`
