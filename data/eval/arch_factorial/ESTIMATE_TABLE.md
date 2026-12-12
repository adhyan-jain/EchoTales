# Architecture factorial: no-spend estimate (v3)

Prices are AWS first-party `AmazonBedrock` list prices; tax 18%; retry reserve 10% of gross; cap $15. Input tokens are counted with the public tokenizer plus chat template for DeepSeek, Qwen3 and gpt-oss, and estimated (DeepSeek x1.15) for Grok and Claude. Reasoning tokens are priced as output; their expected/worst values are assumptions until the pilot. Coverage = items run / items in the prereg set for that arm and evidence class. Development and untouched-test rows are never pooled. Claude columns are what-if only (Marketplace-billed, excluded from the total).

| stage | model | experiment | arm | evidence | cov % | records | input tok | max out (answer cap x records) | expected out | reasoning exp | reasoning worst | exp $ pre-tax | exp $ gross | worst $ pre-tax | worst $ gross | retry reserve $ |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| a | DeepSeek V3.2 | e1_chartom | D | test, untouched | 100.0 | 200 | 276,545 | 1,200 | 400 | 0 | 0 | 0.1722 | 0.2032 | 0.1737 | 0.2049 | 0.0203 |
| a | DeepSeek V3.2 | e1_chartom (round 2 linking) | E | test, untouched | 100.0 | 200 | 149,119 | 1,200 | 400 | 0 | 0 | 0.0932 | 0.1100 | 0.0947 | 0.1117 | 0.0110 |
| a | DeepSeek V3.2 | e1_chartom | N | test, untouched | 100.0 | 200 | 30,155 | 1,200 | 400 | 0 | 0 | 0.0194 | 0.0229 | 0.0209 | 0.0247 | 0.0023 |
| a | DeepSeek V3.2 | e1_chartom | R | test, untouched | 100.0 | 200 | 144,411 | 1,200 | 400 | 0 | 0 | 0.0903 | 0.1065 | 0.0918 | 0.1083 | 0.0107 |
| a | DeepSeek V3.2 | e1_chartom | X | test, untouched | 100.0 | 180 | 248,302 | 162,000 | 73,980 | 0 | 0 | 0.2908 | 0.3432 | 0.4536 | 0.5353 | 0.0343 |
| a | DeepSeek V3.2 | e1_opentom | D | test, untouched | 100.0 | 600 | 187,065 | 14,400 | 3,600 | 0 | 0 | 0.1226 | 0.1447 | 0.1426 | 0.1683 | 0.0145 |
| a | DeepSeek V3.2 | e1_opentom (round 2 linking) | E | test, untouched | 100.0 | 139 | 54,024 | 3,336 | 834 | 0 | 0 | 0.0350 | 0.0413 | 0.0397 | 0.0468 | 0.0041 |
| a | DeepSeek V3.2 | e1_opentom | N | test, untouched | 100.0 | 600 | 44,510 | 14,400 | 3,600 | 0 | 0 | 0.0343 | 0.0404 | 0.0542 | 0.0640 | 0.0040 |
| a | DeepSeek V3.2 | e1_opentom | R | test, untouched | 100.0 | 600 | 224,688 | 14,400 | 3,600 | 0 | 0 | 0.1460 | 0.1722 | 0.1659 | 0.1958 | 0.0172 |
| a | DeepSeek V3.2 | e1_opentom | X | test, untouched | 100.0 | 92 | 39,907 | 82,800 | 5,980 | 0 | 0 | 0.0358 | 0.0423 | 0.1779 | 0.2099 | 0.0042 |
| a | DeepSeek V3.2 | e3 | D | development | 100.0 | 89 | 417,127 | 231,660 | 128,100 | 0 | 0 | 0.4956 | 0.5848 | 0.6872 | 0.8109 | 0.0585 |
| a | DeepSeek V3.2 | e3 (round 2 linking) | D | development | 100.0 | 9 | 60,327 | 7,020 | 5,550 | 0 | 0 | 0.0477 | 0.0563 | 0.0504 | 0.0595 | 0.0056 |
| a | DeepSeek V3.2 | e3 | D | test, exposed P&P ch21-61 (never tuned) | 100.0 | 21 | 207,537 | 119,804 | 70,940 | 0 | 0 | 0.2599 | 0.3067 | 0.3503 | 0.4134 | 0.0307 |
| a | DeepSeek V3.2 | e3 (round 2 linking) | D | test, exposed P&P ch21-61 (never tuned) | 100.0 | 21 | 195,253 | 16,152 | 12,760 | 0 | 0 | 0.1447 | 0.1707 | 0.1509 | 0.1781 | 0.0171 |
| a | DeepSeek V3.2 | e2 | D | test, untouched | 100.0 | 16 | 5,299 | 128 | 48 | 0 | 0 | 0.0034 | 0.0040 | 0.0035 | 0.0042 | 0.0004 |
| a | DeepSeek V3.2 | e2 | E | test, untouched | 100.0 | 16 | 1,924 | 128 | 48 | 0 | 0 | 0.0013 | 0.0015 | 0.0014 | 0.0017 | 0.0002 |
| a | DeepSeek V3.2 | e2 | N | test, untouched | 100.0 | 16 | 1,556 | 128 | 48 | 0 | 0 | 0.0011 | 0.0012 | 0.0012 | 0.0014 | 0.0001 |
| a | DeepSeek V3.2 | e2 | R | test, untouched | 100.0 | 16 | 3,397 | 128 | 48 | 0 | 0 | 0.0022 | 0.0026 | 0.0023 | 0.0028 | 0.0003 |
| a | DeepSeek V3.2 | e4 | D | test, untouched | 100.0 | 291 | 153,397 | 132,420 | 47,900 | 0 | 0 | 0.1837 | 0.2168 | 0.3401 | 0.4013 | 0.0217 |
| a | DeepSeek V3.2 | longctx | D-native | test, untouched | 100.0 | 12 | 1,082,648 | 96 | 36 | 0 | 0 | 0.6713 | 0.7921 | 0.6714 | 0.7923 | 0.0792 |
| a | DeepSeek V3.2 | ladder | - | development (P&P ch1-20) | 100.0 | 84 | 250,000~ | 70,000 | 70,000 | 0 | 0 | 0.2845 | 0.3357 | 0.2845 | 0.3357 | 0.0336 |
| b | Qwen3 32B | e1_chartom | D | test, untouched | 100.0 | 200 | 279,363 | 1,200 | 120,400 | 120,000 | 600,000 | 0.1141 | 0.1347 | 0.4026 | 0.4751 | 0.0135 |
| b | Qwen3 32B | e1_chartom (round 2 linking) | E | test, untouched | 100.0 | 200 | 151,409 | 1,200 | 120,400 | 120,000 | 600,000 | 0.0950 | 0.1120 | 0.3834 | 0.4524 | 0.0112 |
| b | Qwen3 32B | e1_chartom | N | test, untouched | 100.0 | 200 | 31,994 | 1,200 | 120,400 | 120,000 | 600,000 | 0.0770 | 0.0909 | 0.3655 | 0.4313 | 0.0091 |
| b | Qwen3 32B | e1_chartom | R | test, untouched | 100.0 | 200 | 146,983 | 1,200 | 120,400 | 120,000 | 600,000 | 0.0943 | 0.1113 | 0.3828 | 0.4517 | 0.0111 |
| b | Qwen3 32B | e1_chartom | X | test, untouched | 100.0 | 180 | 248,682 | 162,000 | 181,980 | 108,000 | 540,000 | 0.1465 | 0.1729 | 0.4585 | 0.5410 | 0.0173 |
| b | Qwen3 32B | e1_opentom | D | test, untouched | 100.0 | 600 | 193,669 | 14,400 | 363,600 | 360,000 | 1,800,000 | 0.2472 | 0.2917 | 1.1177 | 1.3189 | 0.0292 |
| b | Qwen3 32B | e1_opentom (round 2 linking) | E | test, untouched | 100.0 | 139 | 55,319 | 3,336 | 84,234 | 83,400 | 417,000 | 0.0588 | 0.0694 | 0.2605 | 0.3074 | 0.0069 |
| b | Qwen3 32B | e1_opentom | N | test, untouched | 100.0 | 600 | 49,479 | 14,400 | 363,600 | 360,000 | 1,800,000 | 0.2256 | 0.2662 | 1.0961 | 1.2934 | 0.0266 |
| b | Qwen3 32B | e1_opentom | R | test, untouched | 100.0 | 600 | 232,102 | 14,400 | 363,600 | 360,000 | 1,800,000 | 0.2530 | 0.2985 | 1.1235 | 1.3257 | 0.0299 |
| b | Qwen3 32B | e1_opentom | X | test, untouched | 100.0 | 92 | 40,399 | 82,800 | 61,180 | 55,200 | 276,000 | 0.0428 | 0.0505 | 0.2213 | 0.2612 | 0.0050 |
| b | Qwen3 32B | e3 | D | development | 100.0 | 89 | 456,317 | 226,400 | 181,500 | 53,400 | 267,000 | 0.1773 | 0.2093 | 0.3645 | 0.4301 | 0.0209 |
| b | Qwen3 32B | e3 (round 2 linking) | D | development | 100.0 | 9 | 60,327 | 7,020 | 10,950 | 5,400 | 27,000 | 0.0156 | 0.0184 | 0.0295 | 0.0348 | 0.0018 |
| b | Qwen3 32B | e3 | D | test, exposed P&P ch21-61 (never tuned) | 100.0 | 21 | 232,583 | 108,940 | 83,540 | 12,600 | 63,000 | 0.0850 | 0.1003 | 0.1381 | 0.1629 | 0.0100 |
| b | Qwen3 32B | e3 (round 2 linking) | D | test, exposed P&P ch21-61 (never tuned) | 100.0 | 21 | 195,253 | 16,152 | 25,360 | 12,600 | 63,000 | 0.0445 | 0.0525 | 0.0768 | 0.0906 | 0.0053 |
| b | Qwen3 32B | e2 | D | test, untouched | 100.0 | 16 | 5,487 | 128 | 9,648 | 9,600 | 48,000 | 0.0066 | 0.0078 | 0.0297 | 0.0350 | 0.0008 |
| b | Qwen3 32B | e2 | E | test, untouched | 100.0 | 16 | 2,064 | 128 | 9,648 | 9,600 | 48,000 | 0.0061 | 0.0072 | 0.0292 | 0.0344 | 0.0007 |
| b | Qwen3 32B | e2 | N | test, untouched | 100.0 | 16 | 1,719 | 128 | 9,648 | 9,600 | 48,000 | 0.0060 | 0.0071 | 0.0291 | 0.0344 | 0.0007 |
| b | Qwen3 32B | e2 | R | test, untouched | 100.0 | 16 | 3,595 | 128 | 9,648 | 9,600 | 48,000 | 0.0063 | 0.0075 | 0.0294 | 0.0347 | 0.0007 |
| b | Qwen3 32B | e4 | D | test, untouched | 100.0 | 291 | 159,391 | 132,420 | 222,500 | 174,600 | 873,000 | 0.1574 | 0.1857 | 0.6272 | 0.7400 | 0.0186 |
| b | Qwen3 32B | longctx | D-native | test, untouched | 0.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 |
| b | Qwen3 32B | ladder | - | development (P&P ch1-20) | 100.0 | 84 | 250,000~ | 70,000 | 70,000 | 0 | 0 | 0.0795 | 0.0938 | 0.0795 | 0.0938 | 0.0094 |
| c | Grok 4.7 | e1_chartom | D | test, untouched | 26.0 | 52 | 82,962~ | 312 | 41,704 | 41,600 | 208,000 | 0.4161 | 0.4911 | 1.4158 | 1.6706 | 0.0491 |
| c | Grok 4.7 | e1_chartom (round 2 linking) | E | test, untouched | 26.0 | 52 | 45,854~ | 312 | 41,704 | 41,600 | 208,000 | 0.3419 | 0.4035 | 1.3416 | 1.5831 | 0.0403 |
| c | Grok 4.7 | e1_chartom | N | test, untouched | 26.0 | 52 | 9,165~ | 312 | 41,704 | 41,600 | 208,000 | 0.2686 | 0.3169 | 1.2682 | 1.4965 | 0.0317 |
| c | Grok 4.7 | e1_chartom | R | test, untouched | 26.0 | 52 | 45,204~ | 312 | 41,704 | 41,600 | 208,000 | 0.3406 | 0.4019 | 1.3403 | 1.5815 | 0.0402 |
| c | Grok 4.7 | e1_chartom | X | test, untouched | 28.3 | 51 | 81,554~ | 45,900 | 61,761 | 40,800 | 204,000 | 0.5337 | 0.6297 | 1.6625 | 1.9618 | 0.0630 |
| c | Grok 4.7 | e1_opentom | D | test, untouched | 3.7 | 22 | 8,047~ | 528 | 17,732 | 17,600 | 88,000 | 0.1225 | 0.1445 | 0.5473 | 0.6458 | 0.0145 |
| c | Grok 4.7 | e1_opentom (round 2 linking) | E | test, untouched | 5.0 | 7 | 3,197~ | 168 | 5,642 | 5,600 | 28,000 | 0.0402 | 0.0475 | 0.1754 | 0.2070 | 0.0047 |
| c | Grok 4.7 | e1_opentom | N | test, untouched | 3.7 | 22 | 1,863~ | 528 | 17,732 | 17,600 | 88,000 | 0.1101 | 0.1299 | 0.5349 | 0.6312 | 0.0130 |
| c | Grok 4.7 | e1_opentom | R | test, untouched | 3.7 | 22 | 9,503~ | 528 | 17,732 | 17,600 | 88,000 | 0.1254 | 0.1480 | 0.5502 | 0.6492 | 0.0148 |
| c | Grok 4.7 | e1_opentom | X | test, untouched | 19.6 | 18 | 9,164~ | 16,200 | 15,570 | 14,400 | 72,000 | 0.1117 | 0.1319 | 0.5475 | 0.6461 | 0.0132 |
| c | Grok 4.7 | e2 | D | test, untouched | 100.0 | 16 | 6,082~ | 128 | 12,848 | 12,800 | 64,000 | 0.0893 | 0.1053 | 0.3969 | 0.4684 | 0.0105 |
| c | Grok 4.7 | e2 | E | test, untouched | 100.0 | 16 | 2,202~ | 128 | 12,848 | 12,800 | 64,000 | 0.0815 | 0.0962 | 0.3892 | 0.4592 | 0.0096 |
| c | Grok 4.7 | e2 | N | test, untouched | 100.0 | 16 | 1,780~ | 128 | 12,848 | 12,800 | 64,000 | 0.0806 | 0.0952 | 0.3883 | 0.4582 | 0.0095 |
| c | Grok 4.7 | e2 | R | test, untouched | 100.0 | 16 | 3,895~ | 128 | 12,848 | 12,800 | 64,000 | 0.0849 | 0.1002 | 0.3926 | 0.4632 | 0.0100 |
| c | Grok 4.7 | e3 | D | development | 11.2 | 10 | 46,330~ | 21,736 | 19,710 | 8,000 | 40,000 | 0.2109 | 0.2489 | 0.4631 | 0.5464 | 0.0249 |
| info | Sonnet 5.5 (what-if: Marketplace-billed, excluded) | e1_chartom | D | test, untouched | 26.0 | 52 | 82,962~ | 312 | 104 | 0 | 0 | 0.1670 | 0.1970 | 0.1690 | 0.1995 | 0.0197 |
| info | Sonnet 5.5 (what-if: Marketplace-billed, excluded) | e1_chartom (round 2 linking) | E | test, untouched | 26.0 | 52 | 45,854~ | 312 | 104 | 0 | 0 | 0.0927 | 0.1094 | 0.0948 | 0.1119 | 0.0109 |
| info | Sonnet 5.5 (what-if: Marketplace-billed, excluded) | e1_chartom | N | test, untouched | 26.0 | 52 | 9,165~ | 312 | 104 | 0 | 0 | 0.0194 | 0.0229 | 0.0215 | 0.0253 | 0.0023 |
| info | Sonnet 5.5 (what-if: Marketplace-billed, excluded) | e1_chartom | R | test, untouched | 26.0 | 52 | 45,204~ | 312 | 104 | 0 | 0 | 0.0914 | 0.1079 | 0.0935 | 0.1104 | 0.0108 |
| info | Sonnet 5.5 (what-if: Marketplace-billed, excluded) | e1_chartom | X | test, untouched | 28.3 | 51 | 81,554~ | 45,900 | 20,961 | 0 | 0 | 0.3727 | 0.4398 | 0.6221 | 0.7341 | 0.0440 |
| info | Sonnet 5.5 (what-if: Marketplace-billed, excluded) | e1_opentom | D | test, untouched | 3.7 | 22 | 8,047~ | 528 | 132 | 0 | 0 | 0.0174 | 0.0205 | 0.0214 | 0.0252 | 0.0021 |
| info | Sonnet 5.5 (what-if: Marketplace-billed, excluded) | e1_opentom (round 2 linking) | E | test, untouched | 5.0 | 7 | 3,197~ | 168 | 42 | 0 | 0 | 0.0068 | 0.0080 | 0.0081 | 0.0095 | 0.0008 |
| info | Sonnet 5.5 (what-if: Marketplace-billed, excluded) | e1_opentom | N | test, untouched | 3.7 | 22 | 1,863~ | 528 | 132 | 0 | 0 | 0.0050 | 0.0060 | 0.0090 | 0.0106 | 0.0006 |
| info | Sonnet 5.5 (what-if: Marketplace-billed, excluded) | e1_opentom | R | test, untouched | 3.7 | 22 | 9,503~ | 528 | 132 | 0 | 0 | 0.0203 | 0.0240 | 0.0243 | 0.0287 | 0.0024 |
| info | Sonnet 5.5 (what-if: Marketplace-billed, excluded) | e1_opentom | X | test, untouched | 19.6 | 18 | 9,164~ | 16,200 | 1,170 | 0 | 0 | 0.0300 | 0.0354 | 0.1803 | 0.2128 | 0.0035 |
| info | Sonnet 5.5 (what-if: Marketplace-billed, excluded) | e2 | D | test, untouched | 100.0 | 16 | 6,082~ | 128 | 48 | 0 | 0 | 0.0126 | 0.0149 | 0.0134 | 0.0159 | 0.0015 |
| info | Sonnet 5.5 (what-if: Marketplace-billed, excluded) | e2 | E | test, untouched | 100.0 | 16 | 2,202~ | 128 | 48 | 0 | 0 | 0.0049 | 0.0058 | 0.0057 | 0.0067 | 0.0006 |
| info | Sonnet 5.5 (what-if: Marketplace-billed, excluded) | e2 | N | test, untouched | 100.0 | 16 | 1,780~ | 128 | 48 | 0 | 0 | 0.0040 | 0.0048 | 0.0048 | 0.0057 | 0.0005 |
| info | Sonnet 5.5 (what-if: Marketplace-billed, excluded) | e2 | R | test, untouched | 100.0 | 16 | 3,895~ | 128 | 48 | 0 | 0 | 0.0083 | 0.0098 | 0.0091 | 0.0107 | 0.0010 |
| info | Sonnet 5.5 (what-if: Marketplace-billed, excluded) | e3 | D | development | 11.2 | 10 | 46,330~ | 21,736 | 11,710 | 0 | 0 | 0.2098 | 0.2475 | 0.3100 | 0.3658 | 0.0248 |
| info | Sonnet 4.6 (what-if: Marketplace-billed, excluded) | e1_chartom | D | test, untouched | 26.0 | 52 | 82,962~ | 312 | 104 | 0 | 0 | 0.2504 | 0.2955 | 0.2536 | 0.2992 | 0.0296 |
| info | Sonnet 4.6 (what-if: Marketplace-billed, excluded) | e1_chartom (round 2 linking) | E | test, untouched | 26.0 | 52 | 45,854~ | 312 | 104 | 0 | 0 | 0.1391 | 0.1642 | 0.1422 | 0.1678 | 0.0164 |
| info | Sonnet 4.6 (what-if: Marketplace-billed, excluded) | e1_chartom | N | test, untouched | 26.0 | 52 | 9,165~ | 312 | 104 | 0 | 0 | 0.0291 | 0.0343 | 0.0322 | 0.0380 | 0.0034 |
| info | Sonnet 4.6 (what-if: Marketplace-billed, excluded) | e1_chartom | R | test, untouched | 26.0 | 52 | 45,204~ | 312 | 104 | 0 | 0 | 0.1372 | 0.1619 | 0.1403 | 0.1655 | 0.0162 |
| info | Sonnet 4.6 (what-if: Marketplace-billed, excluded) | e1_chartom | X | test, untouched | 28.3 | 51 | 81,554~ | 45,900 | 20,961 | 0 | 0 | 0.5591 | 0.6597 | 0.9332 | 1.1011 | 0.0660 |
| info | Sonnet 4.6 (what-if: Marketplace-billed, excluded) | e1_opentom | D | test, untouched | 3.7 | 22 | 8,047~ | 528 | 132 | 0 | 0 | 0.0261 | 0.0308 | 0.0321 | 0.0378 | 0.0031 |
| info | Sonnet 4.6 (what-if: Marketplace-billed, excluded) | e1_opentom (round 2 linking) | E | test, untouched | 5.0 | 7 | 3,197~ | 168 | 42 | 0 | 0 | 0.0102 | 0.0121 | 0.0121 | 0.0143 | 0.0012 |
| info | Sonnet 4.6 (what-if: Marketplace-billed, excluded) | e1_opentom | N | test, untouched | 3.7 | 22 | 1,863~ | 528 | 132 | 0 | 0 | 0.0076 | 0.0089 | 0.0135 | 0.0159 | 0.0009 |
| info | Sonnet 4.6 (what-if: Marketplace-billed, excluded) | e1_opentom | R | test, untouched | 3.7 | 22 | 9,503~ | 528 | 132 | 0 | 0 | 0.0305 | 0.0360 | 0.0364 | 0.0430 | 0.0036 |
| info | Sonnet 4.6 (what-if: Marketplace-billed, excluded) | e1_opentom | X | test, untouched | 19.6 | 18 | 9,164~ | 16,200 | 1,170 | 0 | 0 | 0.0450 | 0.0531 | 0.2705 | 0.3192 | 0.0053 |
| info | Sonnet 4.6 (what-if: Marketplace-billed, excluded) | e2 | D | test, untouched | 100.0 | 16 | 6,082~ | 128 | 48 | 0 | 0 | 0.0190 | 0.0224 | 0.0202 | 0.0238 | 0.0022 |
| info | Sonnet 4.6 (what-if: Marketplace-billed, excluded) | e2 | E | test, untouched | 100.0 | 16 | 2,202~ | 128 | 48 | 0 | 0 | 0.0073 | 0.0086 | 0.0085 | 0.0101 | 0.0009 |
| info | Sonnet 4.6 (what-if: Marketplace-billed, excluded) | e2 | N | test, untouched | 100.0 | 16 | 1,780~ | 128 | 48 | 0 | 0 | 0.0061 | 0.0072 | 0.0073 | 0.0086 | 0.0007 |
| info | Sonnet 4.6 (what-if: Marketplace-billed, excluded) | e2 | R | test, untouched | 100.0 | 16 | 3,895~ | 128 | 48 | 0 | 0 | 0.0124 | 0.0146 | 0.0136 | 0.0161 | 0.0015 |
| info | Sonnet 4.6 (what-if: Marketplace-billed, excluded) | e3 | D | development | 11.2 | 10 | 46,330~ | 21,736 | 11,710 | 0 | 0 | 0.3146 | 0.3713 | 0.4650 | 0.5487 | 0.0371 |
| info | gpt-oss-120b (info) | e1_chartom | D | test, untouched | 26.0 | 52 | 75,085 | 312 | 26,104 | 26,000 | 156,000 | 0.0269 | 0.0318 | 0.1050 | 0.1240 | 0.0032 |
| info | gpt-oss-120b (info) | e1_chartom (round 2 linking) | E | test, untouched | 26.0 | 52 | 43,147 | 312 | 26,104 | 26,000 | 156,000 | 0.0221 | 0.0261 | 0.1003 | 0.1183 | 0.0026 |
| info | gpt-oss-120b (info) | e1_chartom | N | test, untouched | 26.0 | 52 | 11,611 | 312 | 26,104 | 26,000 | 156,000 | 0.0174 | 0.0205 | 0.0955 | 0.1127 | 0.0021 |
| info | gpt-oss-120b (info) | e1_chartom | R | test, untouched | 26.0 | 52 | 42,636 | 312 | 26,104 | 26,000 | 156,000 | 0.0221 | 0.0260 | 0.1002 | 0.1182 | 0.0026 |
| info | gpt-oss-120b (info) | e1_chartom | X | test, untouched | 28.3 | 51 | 73,213 | 45,900 | 46,461 | 25,500 | 153,000 | 0.0389 | 0.0459 | 0.1303 | 0.1538 | 0.0046 |
| info | gpt-oss-120b (info) | e1_opentom | D | test, untouched | 3.7 | 22 | 8,514 | 528 | 11,132 | 11,000 | 66,000 | 0.0080 | 0.0094 | 0.0412 | 0.0486 | 0.0009 |
| info | gpt-oss-120b (info) | e1_opentom (round 2 linking) | E | test, untouched | 5.0 | 7 | 3,240 | 168 | 3,542 | 3,500 | 21,000 | 0.0026 | 0.0031 | 0.0132 | 0.0156 | 0.0003 |
| info | gpt-oss-120b (info) | e1_opentom | N | test, untouched | 3.7 | 22 | 3,170 | 528 | 11,132 | 11,000 | 66,000 | 0.0072 | 0.0084 | 0.0404 | 0.0477 | 0.0008 |
| info | gpt-oss-120b (info) | e1_opentom | R | test, untouched | 3.7 | 22 | 9,759 | 528 | 11,132 | 11,000 | 66,000 | 0.0081 | 0.0096 | 0.0414 | 0.0488 | 0.0010 |
| info | gpt-oss-120b (info) | e1_opentom | X | test, untouched | 19.6 | 18 | 9,118 | 16,200 | 10,170 | 9,000 | 54,000 | 0.0075 | 0.0088 | 0.0435 | 0.0513 | 0.0009 |
| info | gpt-oss-120b (info) | e2 | D | test, untouched | 100.0 | 16 | 6,416 | 128 | 8,048 | 8,000 | 48,000 | 0.0058 | 0.0068 | 0.0298 | 0.0352 | 0.0007 |
| info | gpt-oss-120b (info) | e2 | E | test, untouched | 100.0 | 16 | 3,044 | 128 | 8,048 | 8,000 | 48,000 | 0.0053 | 0.0062 | 0.0293 | 0.0346 | 0.0006 |
| info | gpt-oss-120b (info) | e2 | N | test, untouched | 100.0 | 16 | 2,708 | 128 | 8,048 | 8,000 | 48,000 | 0.0052 | 0.0062 | 0.0293 | 0.0346 | 0.0006 |
| info | gpt-oss-120b (info) | e2 | R | test, untouched | 100.0 | 16 | 4,530 | 128 | 8,048 | 8,000 | 48,000 | 0.0055 | 0.0065 | 0.0296 | 0.0349 | 0.0006 |
| info | gpt-oss-120b (info) | e3 | D | development | 11.2 | 10 | 40,505 | 21,736 | 16,710 | 5,000 | 30,000 | 0.0161 | 0.0190 | 0.0371 | 0.0438 | 0.0019 |
| d | DeepSeek V3.2 | ceiling_e2 (unrestricted, reasoning on) (reasoning on) | D-native | test, untouched | 100.0 | 12 | 588,151 | 72,000 | 48,120 | 0 | 0 | 0.4537 | 0.5353 | 0.4979 | 0.5875 | 0.0535 |
| d | DeepSeek V3.2 | ceiling_chartom (unrestricted, reasoning on) (reasoning on) | D-native | test, untouched | 100.0 | 50 | 73,833 | 300,000 | 200,500 | 0 | 0 | 0.4167 | 0.4917 | 0.6008 | 0.7089 | 0.0492 |
| d | DeepSeek V3.2 | e1_chartom (reasoning probe, D arm) (reasoning on) | D | test, untouched | 52.0 | 104 | 141,403 | 624 | 208,208 | 208,000 | 416,000 | 0.4729 | 0.5580 | 0.8584 | 1.0129 | 0.0558 |
| d | DeepSeek V3.2 | e1_opentom (reasoning probe, D arm) (reasoning on) | D | test, untouched | 51.8 | 311 | 97,183 | 7,464 | 623,866 | 622,000 | 1,244,000 | 1.2144 | 1.4330 | 2.3755 | 2.8030 | 0.1433 |
| d | DeepSeek V3.2 | e2 (reasoning probe, D arm) (reasoning on) | D | test, untouched | 62.5 | 10 | 3,776 | 80 | 20,030 | 20,000 | 40,000 | 0.0394 | 0.0465 | 0.0765 | 0.0903 | 0.0046 |
| d | DeepSeek V3.2 | e3 (reasoning probe, D arm) (reasoning on) | D | development | 46.1 | 41 | 168,138 | 94,052 | 133,095 | 82,000 | 164,000 | 0.3505 | 0.4136 | 0.5816 | 0.6863 | 0.0414 |
| d | DeepSeek V3.2 | e3 (reasoning probe, D arm) (reasoning on) | D | test, exposed P&P ch21-61 (never tuned) | 100.0 | 21 | 207,537 | 88,032 | 112,940 | 42,000 | 84,000 | 0.3376 | 0.3984 | 0.4469 | 0.5274 | 0.0398 |
| d | DeepSeek V3.2 | e3 (reasoning probe, D arm) (round 2 linking) (reasoning on) | D | test, exposed P&P ch21-61 (never tuned) | 100.0 | 21 | 195,253 | 16,152 | 54,760 | 42,000 | 84,000 | 0.2224 | 0.2624 | 0.3063 | 0.3615 | 0.0262 |

## Totals

- Expected gross: **$13.6164** (with retry reserve $14.9783); cap $15.
- Worst-case gross (every call hits its cap, reasoning allowance included): **$33.4658** (with reserve $36.8119).
- Stage plan (gross with retry): a DeepSeek $4.0695, b Qwen3 $2.5165, c Grok $3.8396, d DeepSeek reasoning $4.5527; combined **$14.9783**.
- Ledger behaviour: a DeepSeek core -> b Qwen3 32B -> c Grok subset -> d DeepSeek reasoning (unrestricted, then probe): the ledger refuses the first reservation past the cap, so an overrun cuts d first, then c. If every call ran to its cap the ledger would allow: stage a 100% (worst $5.1379); stage b 100% (worst $9.4037); stage c 3% (worst $14.8148); stage d 0% (worst $7.4555).
- Grok: LitBank only (10 docs): P&P test (chunks + linking) would add $1.92 gross and does not fit; E1 CharToM fraction 0.25; OpenToM fraction 0.03.

## Per-experiment analysis plan

### E1 CharToM-QA (human-gold anchor)
- Primary metric: accuracy per arm (D, R, E, N)
- Secondary metrics: accuracy by question dimension; E-minus-D gain; N-arm contamination floor
- Statistics: paired permutation (sign-flip) on item-level correctness between arms and between tiers, Holm within the E1 family; bootstrap 95% CI per cell; interaction: (E-D) gain compared across tiers by permutation on the paired differences

### E1 OpenToM (LLM-drafted proxy)
- Primary metric: accuracy per arm
- Secondary metrics: accuracy by question stratum; abstain/parse rate
- Statistics: as E1 CharToM; reported separately, never pooled with CharToM

### E2 spoiler dossiers (16 public-domain cases)
- Primary metric: label accuracy per arm
- Secondary metrics: per disclosure type; N-arm floor
- Statistics: as E1; n=16 so intervals are wide and stated

### E3 coreference (round 1 chunks + round 2 linking)
- Primary metric: LEA F1 (shared_person view, whole book after linking)
- Secondary metrics: CoNLL F1, false merges per 100 predicted links, splits per 100 gold links, linking coverage
- Statistics: jackknife over documents (fair.jackknife_pseudovalues), sign-flip on per-unit differences, Holm; P&P ch21-61 is exposed-but-never-tuned and is the primary split; P&P ch1-20 and LitBank-80 are development and never pooled with it

### E4 MAVEN-Arg validation subset (300 docs)
- Primary metric: argument F1 (role-aware, overlap match)
- Secondary metrics: precision, recall
- Statistics: paired permutation over documents between arms/tiers, Holm, bootstrap 95% CI

### Long-context probe (12 E2 cases, full book prefix)
- Primary metric: label accuracy
- Secondary metrics: -
- Statistics: descriptive only (n=12); never pooled with controlled arms

### Unrestricted baseline, reasoning on (E2 12 cases)
- Primary metric: label accuracy
- Secondary metrics: -
- Statistics: descriptive; separate result file

### Unrestricted baseline, reasoning on (CharToM 50 rows)
- Primary metric: accuracy
- Secondary metrics: -
- Statistics: descriptive; separate result file

Interaction test (all families): the E-minus-D gain per tier is computed per item; two tiers are compared by sign-flip permutation on the paired difference of those gains (`arch_factorial_score.interaction`).
