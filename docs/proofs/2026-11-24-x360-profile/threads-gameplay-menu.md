## menu

Vertical blanks 333..506, 173 frames, 21.67 ms a frame on the wall clock.

| Part | Game thread ms/frame | All threads ms/frame |
|---|---|---|
| translated game code | 2.75 | 14.61 |
| call dispatch (lookup by address) | 3.26 | 7.58 |
| kernel and system-library calls | 0.13 | 5.34 |
| graphics: command translation, draw submission, driver | 11.88 | 11.88 |
| present, waiting and idle (thread blocked) | 0.93 | 317.69 |
| other translated-code runtime (memory, FPU) | 1.16 | 1.31 |
| C runtime and libraries (memcpy and the like) | 1.72 | 11.14 |
| other Core and kit code (sound, input, log) | 0.11 | 0.87 |
| ready but not run by Windows | 0.17 | 27.36 |

| Thread | Entry | Busy ms/frame | Translated | Dispatch | System | Graphics | Waiting |
|---|---|---|---|---|---|---|---|
| game thread | 82a78630 | 21.01 | 2.75 | 3.26 | 0.13 | 11.88 | 0.93 |
| thread 2 | 82a46b18 | 0.27 | 0.00 | 0.04 | 0.23 | 0.00 | 17.62 |
| thread 3 | 82a78630 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 22.11 |
| thread 4 | 82a78630 | 4.81 | 2.35 | 0.63 | 0.91 | 0.00 | 13.62 |
| thread 5 | 82a78630 | 6.59 | 2.92 | 1.36 | 1.16 | 0.00 | 10.99 |
| thread 6 | 82a78630 | 5.91 | 2.52 | 0.99 | 0.93 | 0.00 | 11.52 |
| thread 7 | 82a78630 | 6.18 | 2.60 | 1.00 | 1.14 | 0.00 | 11.22 |
| thread 8 | 82a78630 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 22.09 |
| thread 9 | 82a78630 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 22.09 |
| thread 10 | 82a041b8 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 18.89 |
| thread 11 | 82a0f4f0 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 22.09 |
| thread 12 | 82a78630 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 22.09 |
| thread 14 | 82a78630 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 22.09 |
| thread 15 | 00000000 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 22.09 |
| thread 16 | 82a78630 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 22.09 |
| thread 17 | 82a78630 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 22.09 |
| thread 18 | 82a78630 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 22.09 |
| thread 19 | 82a78630 | 7.96 | 1.48 | 0.30 | 0.85 | 0.00 | 11.94 |

Guest functions by self ms/frame: fn_826c7938 5.74, fn_8281a320 0.51, fn_8263d428 0.44, fn_82964bd0 0.28, fn_827bc268 0.27, fn_82651a20 0.25, fn_828af6f0 0.25, fn_82a4ea80 0.23, fn_82817590 0.21, fn_8278eec0 0.17, fn_82ea2db0 0.17, fn_82981920 0.15, fn_823fafc0 0.11, fn_82853cc8 0.11, fn_828544e0 0.11, fn_82d99360 0.11, fn_82ec31e0 0.11, fn_82995ff0 0.09, fn_82a45878 0.09, fn_82a55c68 0.09

By inclusive ms/frame: fn_82a78630 51.60, fn_829b89e8 23.00, fn_8296cea8 20.90, fn_8296aa98 20.62, fn_829b8708 18.55, fn_8298a120 17.02, fn_829be4e8 10.63, fn_829ae178 9.46, fn_82743a40 9.42, fn_82d42b78 7.69, fn_82d31ad0 6.88, fn_82d93688 6.78, fn_82d93518 6.75, fn_82d93170 6.58, fn_829ab260 6.10, fn_8299a790 5.93, fn_829ab790 5.57, fn_82d92e80 5.25, fn_82ec29a0 4.96, fn_82ec0ed8 4.96

Translated functions seen: 199; 60 hold 80% of translated time.
Of those 60: 0 have a verdict, 0 PASS.
Calls through the lookup per tick (whole sampled stretch): 221609 translated, 10318 imports, 5045 library entries.

## gameplay

Vertical blanks 845..2200, 1355 frames, 55.18 ms a frame on the wall clock.

| Part | Game thread ms/frame | All threads ms/frame |
|---|---|---|
| translated game code | 5.23 | 82.92 |
| call dispatch (lookup by address) | 4.49 | 28.63 |
| kernel and system-library calls | 0.54 | 10.77 |
| graphics: command translation, draw submission, driver | 31.15 | 31.15 |
| present, waiting and idle (thread blocked) | 2.59 | 722.93 |
| other translated-code runtime (memory, FPU) | 2.30 | 2.88 |
| C runtime and libraries (memcpy and the like) | 6.87 | 62.92 |
| other Core and kit code (sound, input, log) | 0.37 | 4.35 |
| ready but not run by Windows | 1.61 | 46.04 |

| Thread | Entry | Busy ms/frame | Translated | Dispatch | System | Graphics | Waiting |
|---|---|---|---|---|---|---|---|
| game thread | 82a78630 | 50.94 | 5.23 | 4.49 | 0.54 | 31.15 | 2.59 |
| thread 2 | 82a46b18 | 3.83 | 1.15 | 1.35 | 0.93 | 0.00 | 47.34 |
| thread 3 | 82a78630 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 55.14 |
| thread 4 | 82a78630 | 31.00 | 16.34 | 6.46 | 2.34 | 0.00 | 17.62 |
| thread 5 | 82a78630 | 27.95 | 14.88 | 4.98 | 2.39 | 0.00 | 20.13 |
| thread 6 | 82a78630 | 27.69 | 14.83 | 5.14 | 2.38 | 0.00 | 20.34 |
| thread 7 | 82a78630 | 27.98 | 15.28 | 5.05 | 2.15 | 0.00 | 20.45 |
| thread 8 | 82a78630 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 55.14 |
| thread 9 | 82a78630 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 55.14 |
| thread 10 | 82a041b8 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 42.32 |
| thread 11 | 82a0f4f0 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 55.10 |
| thread 12 | 82a78630 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 55.14 |
| thread 14 | 82a78630 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 55.14 |
| thread 15 | 00000000 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 55.14 |
| thread 16 | 82a78630 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 55.14 |
| thread 17 | 82a78630 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 55.14 |
| thread 18 | 82a78630 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 55.14 |
| thread 19 | 82a78630 | 54.23 | 15.21 | 1.16 | 0.04 | 0.00 | 0.77 |

Guest functions by self ms/frame: fn_826c7938 28.97, fn_827bc268 4.30, fn_8263d428 3.52, fn_82651a20 2.83, fn_8281a320 2.23, fn_827bbb70 1.71, fn_82ec1178 1.47, fn_82d9ebd0 1.39, fn_828af6f0 1.15, fn_82962430 1.13, fn_829ed7f8 1.06, fn_82d98270 1.04, fn_828d4210 0.99, fn_823fafc0 0.93, fn_82964bd0 0.90, fn_829012f8 0.73, fn_828d8870 0.68, fn_828d7790 0.62, fn_829efaa8 0.56, fn_82905590 0.55

By inclusive ms/frame: fn_82a78630 215.44, fn_829b89e8 112.47, fn_829b8708 107.58, fn_82d31ad0 52.41, fn_82d42b78 52.41, fn_82d93688 52.05, fn_82d93518 51.88, fn_82d93170 51.73, fn_8296cea8 50.56, fn_8296aa98 49.90, fn_8284d4e0 45.14, fn_829be4e8 44.73, fn_8298a120 41.06, fn_824df608 33.91, fn_82d9ac78 24.74, fn_82ec29a0 24.04, fn_82ec1178 24.04, fn_82d92e80 23.92, fn_8299a790 22.94, fn_829be2e8 22.04

Translated functions seen: 1014; 56 hold 80% of translated time.
Of those 56: 0 have a verdict, 0 PASS.
Calls through the lookup per tick (whole sampled stretch): 221609 translated, 10318 imports, 5045 library entries.
