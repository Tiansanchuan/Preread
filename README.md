# Preread（先读）· 英文阅读生词助手

读之前先学生词，再读带标注的原文；所有词条与复习进度保存在 `data/vocab.db`。

## 安装（一次）
```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
.venv/Scripts/python -m spacy download en_core_web_sm
.venv/Scripts/python scripts/build_ecdict.py      # 下载并构建离线词典
```

## 日常使用
1. `.venv/Scripts/python -m app.cli serve`，打开 http://127.0.0.1:8765
2. 添加文章（PDF / Word / md / txt / 图片）→ 勾选不会的词 → 提交
3. 提交后网页会调用本机的 Claude Code 生成讲解，约一分钟（用 Claude 订阅额度，需已登录；图片/扫描件要先点「识别文字」）。没装 Claude Code 或想手动处理时，在 Claude Code 里运行 `/prep`
4. 回网页：预习 → 阅读 → 读完了 → 删除文章
5. 每天到「复习」页复习

## 备份
`.venv/Scripts/python -m app.cli backup <路径>`（安全备份，服务运行时也可用）。
只有在服务已停止时，才可以直接复制 `data/vocab.db`。

## 测试
`.venv/Scripts/python -m pytest`
