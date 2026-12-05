# buscheck 负向测试夹具

`src/verify/buscheck.py` 的三个反例。每个都是「换芯后本应 PASS，但被人为改坏一处」的图，
用来证明该模块会真的报错，而不是永远返回 PASS。

| 文件 | 篡改内容 | 期望 |
|---|---|---|
| `neg1.json` | 上拉 R4 的另一端由 `V33` 挪到 `VBAT` | FAIL：上下拉归属变化 `R4@V33 → R4@VBAT` |
| `neg2.json` | EEPROM 的 SCL 脚从 `I2C1_SCL` 摘掉 | FAIL：从设备变化 `['U2'] → []` |
| `neg3.json` | 整条 `I2C1_SDA` 网络删除 | FAIL：总线消失 |

复跑：

```bash
python -m src.verify.buscheck --before evidence/case-f/g_before.json \
                              --after  tests/fixtures/buscheck/neg1.json
```

三个都必须输出 `判定：FAIL`。若哪个返回 PASS，说明判据退化了。
