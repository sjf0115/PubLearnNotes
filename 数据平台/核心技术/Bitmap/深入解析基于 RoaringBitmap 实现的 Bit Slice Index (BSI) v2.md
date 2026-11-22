# 深入解析基于 RoaringBitmap 实现的 Bit Slice Index (BSI) v2

> 本文基于 [BitSliceIndex](https://github.com/smartsi/BitSliceIndex) 工程的完整实现，对 BSI 的数据结构、核心算法、序列化体系、64 位扩展以及一路踩过的坑做一次系统性拆解。
>
> 姊妹篇：《深入了解 Bit Slice Index (BSI) 核心算法》侧重算法推导，本文侧重工程实现。

## 1. BSI 核心概念

### 1.1 为什么需要 BSI

RoaringBitmap 擅长回答"**哪些 Key 在集合里**"这类布尔问题：交、并、差、基数，速度极快。但业务上我们经常需要回答"**哪些 Key 的值满足某个条件**"：
- 积分大于 60 的用户有哪些？
- 余额在 [100, 500] 之间的账户有哪些？
- 这批用户的积分总和是多少？

如果把值直接当 Key 存进 Bitmap（比如"积分=60 的用户"存一个 Bitmap），每个值一个 Bitmap，值域一大就爆炸，而且范围查询要做大量 OR 合并。

BSI（Bit Slice Index，位切片索引）的思路完全不同：**不存值本身，而是把值按二进制位"竖着切开"，每一位存一个 Bitmap**。范围查询就转化成了 Bitmap 之间的位运算，O'Neil 算法只需要遍历"位数"次（32 位整数最多 32 次），就能算出任意 `=`、`!=`、`<`、`<=`、`>`、`>=`、`BETWEEN` 的结果集。

### 1.2 一个直观例子：用户积分

假设 10 个用户的积分如下（这也是工程中单元测试使用的示例数据）：

| user_id | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
|---|---|---|---|---|---|---|---|---|---|---|
| score | 48 | 80 | 75 | 19 | 1 | 57 | 63 | 22 | 96 | 34 |

最大值是 96，二进制 `1100000`，共 7 位，所以 BSI 需要 **7 个切片**（slice[0] ~ slice[6]），外加一个**存在位图 ebm**（Existence Bitmap）记录哪些 user_id 有值。

把每个积分竖着按位切开：

```
score:  48      80      75      19      1       57      63      22      96      34
二进制: 1100000 1010000 1001011 0010011 0000001 0111001 0111111 0010110 1100000 0100010

slice[6] (64):   1       1       1       0       0       0       0       0       1       0   -> {1,2,3,9}
slice[5] (32):   1       0       0       0       0       1       1       0       1       1   -> {1,6,7,9,10}
slice[4] (16):   0       1       0       1       0       1       1       1       0       0   -> {2,4,6,7,8}
slice[3] (8):    0       0       0       0       0       1       1       0       0       0   -> {6,7}
slice[2] (4):    0       0       1       0       0       0       1       1       0       0   -> {3,7,8}
slice[1] (2):    0       0       1       1       0       0       1       1       0       1   -> {3,4,7,8,10}
slice[0] (1):    0       0       1       1       1       1       1       0       0       0   -> {3,4,5,6,7}
ebm:             1       1       1       1       1       1       1       1       1       1   -> {1..10}
```

**竖着读一个切片，就是"第 i 位为 1 的所有 Key"；横着读一个 Key 的所有切片，就能还原它的值。** 比如 user_id=3 在 slice[6]、slice[3]、slice[1]、slice[0] 中出现，还原出 `64+8+2+1 = 75`，正是它的积分。

这就是 BSI 的全部秘密：**值域多大不重要，重要的是最大值有几个二进制位**。10 个用户和 10 亿个用户，切片个数一样（只跟最大值位数有关），每个切片内部的存储与查询由 RoaringBitmap 兜底。

## 2. 工程结构与接口设计

### 2.1 工程结构

```
BitSliceIndex
├── pom.xml                                # RoaringBitmap 0.9.23 / Java 8 / JUnit 4.10
└── src
    ├── main/java/org/bitmap
    │   ├── core
    │   │   ├── BitSliceIndex.java         # 32 位 BSI 接口
    │   │   ├── BitSliceIndex64.java       # 64 位 BSI 接口
    │   │   └── Operation.java             # 范围查询操作枚举
    │   ├── intint
    │   │   └── Rbm32BitSliceIndex.java    # Key=int, Value=int 实现
    │   └── longlong
    │       └── Rbm64BitSliceIndex.java    # Key=long, Value=long 实现
    └── test/java/org/bitmap
        ├── Rbm32BitSliceIndexTest.java        # 32 位功能测试
        ├── Rbm32BitSliceIndexBugFixTest.java  # 32 位 Bug 回归测试
        ├── Rbm64BitSliceIndexTest.java        # 64 位功能测试
        └── Rbm64BitSliceIndexBugFixTest.java  # 64 位 Bug 回归测试
```

依赖非常克制，核心只有 RoaringBitmap 一个：

```xml
<dependency>
    <groupId>org.roaringbitmap</groupId>
    <artifactId>RoaringBitmap</artifactId>
    <version>0.9.23</version>
</dependency>
```

> 注意：版本锁定 0.9.23 不是随意的。`Roaring64Bitmap` 在不同版本间的 API 风格和序列化行为差异很大（详见第 8 章），升级前必须重跑全部回归测试。

### 2.2 Operation 枚举

范围查询操作统一抽象成枚举，O'Neil 算法一次实现、七种操作复用：
```java
public enum Operation {
    // 等于
    EQ,
    // 不等于
    NEQ,
    // 小于等于
    LE,
    // 小于
    LT,
    // 大于等于
    GE,
    // 大于
    GT,
    // 区间范围 [lower, upper]
    RANGE
}
```

### 2.3 BitSliceIndex 接口：六组能力

`BitSliceIndex<K, V>` 接口把 BSI 的能力划分为六组，`BitSliceIndex64<K, V>` 与之对称（Bitmap 类型换成 `Roaring64Bitmap`）：

| 分组 | 方法 | 说明 |
|---|---|---|
| 基础信息 | `sliceSize()` / `getLongCardinality()` / `isEmpty()` / `clone()` | 切片个数、Key 基数、判空、深拷贝 |
| 插入 | `put(K, V)` / `putAll(BitSliceIndex)` | 单条插入、批量合并 |
| 删除 | `clear()` / `remove(K)` | 清空、按 Key 删除并返回旧值 |
| 精确查询 | `containsKey(K)` / `containsValue(V)` / `get(K)` / `keys()` / `values()` | 点查与 Key 集合 |
| 极值查询 | `minValue()` / `minValue(rbm)` / `maxValue()` / `maxValue(rbm)` | 全局极值（缓存）与指定 Key 集合内极值 |
| 范围查询 | `eq` / `neq` / `le` / `lt` / `ge` / `gt` / `between` / `sum` | O'Neil 算法家族 + 聚合求和 |
| 序列化 | `serializedSizeInBytes()` + `ByteBuffer` / `DataOutput` / `byte[]` 三组读写 | 持久化与网络传输 |
| 压缩优化 | `runOptimize()` | 触发 RoaringBitmap 内部容器优化 |

两个接口设计决策值得单独说明：
- **决策一：`values()` 直接抛 `UnsupportedOperationException`。** BSI 的存储结构是"按位切片"，要拿到所有值必须对每个 Key 做一次 `getValueInternal` 重建，是 O(基数 × 切片数) 的昂贵操作，与 BSI"面向集合运算"的定位相悖。与其提供一个让人误用的慢方法，不如明确拒绝——需要遍历值的场景本来就不该选 BSI。
- **决策二：`keys()` 返回 `ebm.clone()` 而不是 `ebm` 本身。** ebm 是 BSI 的内部状态，所有增删都必须走 BSI 的方法（否则切片与 ebm 会失配）。返回克隆保护了封装性，调用方拿到手的 Bitmap 随便怎么 `and`/`or` 都不会污染索引。

## 3. 32 位实现深度解析：Rbm32BitSliceIndex

### 3.1 成员变量与构造器契约

```java
public class Rbm32BitSliceIndex implements BitSliceIndex<Integer, Integer> {
    private int maxValue = -1;
    private int minValue = -1;
    private int sliceSize = 0;
    private RoaringBitmap[] slices;
    private RoaringBitmap ebm;
    private boolean runOptimized = false;
```

五个核心字段：

- `slices[]`：切片数组，`slices[i]` 存"第 i 位为 1 的所有 Key"；
- `ebm`：存在位图，存"所有有值的 Key"；
- `minValue` / `maxValue`：极值**缓存**（初始 -1 表示空），避免每次查询都跑贪心消去算法；
- `runOptimized`：是否已做过压缩优化，resize 时让新切片继承该标志。

构造器确立了整个类的**值域契约**：

```java
public Rbm32BitSliceIndex(Integer minValue, Integer maxValue) {
    if (minValue < 0) {
        throw new IllegalArgumentException("Value should be non-negative");
    }
    if (maxValue < minValue) {
        throw new IllegalArgumentException("max value should more than min value");
    }
    // 索引切片个数等于最大整数二进制位数，即32减去最大整数二进制填充0个数
    sliceSize = 32 - Integer.numberOfLeadingZeros(maxValue);
    this.slices = new RoaringBitmap[sliceSize];
    for (int i = 0; i < slices.length; i++) {
        this.slices[i] = new RoaringBitmap();
    }
    this.ebm = new RoaringBitmap();
    this.minValue = minValue;
    this.maxValue = maxValue;
}

public Rbm32BitSliceIndex() {
    this(0, 0);
}
```

三点解读：

1. **Value 必须非负**。BSI 的切片按"无符号二进制位"组织，负数的补码表示会破坏 O'Neil 算法的大小比较语义（负数的最高位是 1，会被算法当成"很大的正数"）。与其静默算错，不如在入口 fail-fast。这条契约贯穿 `put` 和所有范围查询方法。
2. **`sliceSize = 32 - Integer.numberOfLeadingZeros(maxValue)`**，即 max 值的二进制有效位数。max=96（`1100000`）时 leading zeros 是 25，sliceSize = 7。
3. **无参构造器 `this(0, 0)` 得到 sliceSize=0 的空索引**，切片数组随 `put` 动态增长（见 3.2）。这是最常用的姿势：不预知值域，让索引自己长。

### 3.2 resize：切片数组的动态扩容

无参构造的 BSI 初始 sliceSize=0，插入大值时需要扩容：

```java
private void resize(int newSliceSize) {
    if (newSliceSize <= this.sliceSize) {
        // 小于等于之前切片个数不需要调整
        return;
    }
    RoaringBitmap[] newSlices = new RoaringBitmap[newSliceSize];
    // 复制旧切片
    if (this.sliceSize != 0) {
        System.arraycopy(this.slices, 0, newSlices, 0, this.sliceSize);
    }
    // 增加新切片
    for (int i = newSliceSize - 1; i >= this.sliceSize; i--) {
        newSlices[i] = new RoaringBitmap();
        if (this.runOptimized) {
            newSlices[i].runOptimize();
        }
    }
    this.slices = newSlices;
    this.sliceSize = newSliceSize;
}
```

两个细节：

- **只扩不缩**。删除大值后 sliceSize 不回退，多出来的高位切片是空 Bitmap，几乎不占内存，却省去了反复缩容/扩容的抖动。
- **新切片继承 `runOptimized` 标志**。如果用户已经调用过 `runOptimize()`，说明其使用模式偏好压缩后的容器形态，新增切片立即做同样的优化，保持全索引一致。

`System.arraycopy` 复制的是**引用**——旧切片对象原封不动搬进新数组，没有任何 Bitmap 内容的拷贝，扩容成本是 O(sliceSize) 的指针复制，可以忽略。

### 3.3 put：覆盖语义与缓存一致性

`put` 是被 Bug 打磨得最彻底的方法（第 9 章的 Bug 1、Bug 2 都出在这里）：

```java
@Override
public void put(Integer key, Integer value) {
    if (value < 0) {
        throw new IllegalArgumentException("Value should be non-negative");
    }
    // 重复 Key：先删除（remove 内部会正确维护 min/max 缓存），再按纯新增插入
    if (this.containsKey(key)) {
        this.remove(key);
    }
    // 更新最大值和最小值（此时缓存与数据强一致）
    if (this.isEmpty()) {
        this.minValue = value;
        this.maxValue = value;
    } else if (this.minValue > value) {
        this.minValue = value;
    } else if (this.maxValue < value) {
        this.maxValue = value;
    }
    // 调整切片个数（与构造器保持一致，value=0 时不需要额外 bit）
    int newSliceSize = value == 0 ? 0 : 32 - Integer.numberOfLeadingZeros(value);
    resize(newSliceSize);
    // 为指定的 Key 设置 Value
    putValueInternal(key, value);
}
```

执行流程拆解：

1. **负值检查**：与构造器契约一致，fail-fast。
2. **重复 Key 先删后插**。这是修复 Bug 1 的关键设计：`put(2, 200)` 之后再 `put(2, 50)`，如果直接在旧位上叠加，min/max 缓存还记着 200，就"陈旧"了。先调用 `remove(key)`——remove 内部会在删掉极值时重算缓存——然后再走纯新增路径，缓存维护逻辑全部复用，`put` 自己只需要处理"新增后极值可能变小/变大"的单调更新。**用组合代替重写，正确性由 remove 一处保证。**
3. **极值缓存更新**：空索引直接双设；否则只在突破边界时更新。注意删除旧值这一步已经保证了此处缓存与数据强一致。
4. **`value == 0` 特判**：0 的二进制没有任何位为 1，`numberOfLeadingZeros(0) = 32`，不特判会算出 sliceSize=0——恰好也是对的，但语义上显式写出来更清晰，也避免了 `put(0)` 触发一次无意义的 resize 计算歧义。
5. **`putValueInternal` 落位**：

```java
private void putValueInternal(Integer key, Integer value) {
    // 在 value 二进制位对应切片 Bitmap 中添加 key
    // 从低位到高位切片 Bitmap 遍历，如果 value 二进制位对应的 bit 为 1 则对应的切片 Bitmap 添加 key
    for (int i = 0; i < this.sliceSize(); i += 1) {
        if ((value & (1 << i)) > 0) {
            this.slices[i].add(key);
        } else {
            // 一个 Key 只能设置一个 Value，旧值会被新值覆盖
            this.slices[i].remove(key);
        }
    }
    this.ebm.add(key);
}
```

注意 else 分支的 `remove`：bit 为 0 的切片也要**主动清除**该 Key。这是防御性的双保险——虽然先删后插的流程已经保证了进来的 Key 是干净的，但保留这一行让 `putValueInternal` 自身语义完备（幂等地"设置"而非"追加"），任何调用路径都不会残留脏位。

### 3.4 get / remove / clear

**get**：先查 ebm 确认 Key 存在（不存在返回 -1），再逐切片重建值：

```java
private Integer getValueInternal(Integer key) {
    int value = 0;
    for (int i = 0; i < this.sliceSize; i += 1) {
        if (this.slices[i].contains(key)) {
            // 通过位图反向重建原始值
            value |= (1 << i);
        }
    }
    return value;
}
```

横着读切片：Key 出现在 slice[i] 中，就把第 i 位置 1。O(sliceSize) 次 `contains`，RoaringBitmap 的单点查询是容器内二分/位测试，非常快。

**remove**：删除并返回旧值，同时承担极值缓存维护（put 复用它）：

```java
@Override
public Integer remove(Integer key) {
    // 不存在返回 -1
    if (!this.containsKey(key)) {
        return -1;
    }
    Integer removedValue = removeValueInternal(key);
    // 如果被删除的 value 等于当前 min 或 max 缓存值，需要重新计算
    if (this.isEmpty()) {
        this.minValue = -1;
        this.maxValue = -1;
    } else {
        if (removedValue == this.minValue) {
            this.minValue = minValue(ebm);
        }
        if (removedValue == this.maxValue) {
            this.maxValue = maxValue(ebm);
        }
    }
    return removedValue;
}
```

缓存维护策略是**惰性精确**：只有删掉的值恰好等于缓存的 min 或 max 时才重算（重算走 3.6 的贪心消去算法），删中间值零成本。两个 `if` 不是 `else if`——删掉的是唯一 Key 时 value 同时等于 min 和 max，但那时 `isEmpty()` 已经拦截，逻辑上没有漏网。

`removeValueInternal` 是 `getValueInternal` 的镜像：逐切片 `contains` 判位、重建值、顺手 `remove(key)`，最后 `ebm.remove(key)`。

**clear**：

```java
public void clear() {
    this.maxValue = -1;
    this.minValue = -1;
    this.ebm = new RoaringBitmap();
    // 置空数组而非 null，保证 clear 后 serialize/runOptimize 等方法安全
    this.slices = new RoaringBitmap[0];
    this.sliceSize = 0;
}
```

`slices = new RoaringBitmap[0]` 而不是 `null`——这是 Bug 4 的修复（clear 后序列化 NPE）。空数组让 `serialize`/`runOptimize`/`serializedSizeInBytes` 里的 for-each 循环自然跳过，不需要任何判空分支。

### 3.5 putAll：位加法合并（BSI 最精妙的部分）

单条 put 是"设置一个 Key"，`putAll` 是"合并另一个 BSI"——典型场景是分片构建后汇总（各分片的 Key 天然不相交）。初版文章完全没有覆盖这部分，而它恰恰是 BSI 实现里最见功力的地方。

```java
@Override
public void putAll(BitSliceIndex otherBsi) {
    if (null == otherBsi || otherBsi.isEmpty()) {
        return;
    }

    // 前置交集检查：重叠 Key 先删除，实现 Map.putAll 覆盖语义
    // 保证合并时 Key 集合不相交，mergeSliceInternal 的 XOR+进位不会产生位加法错误
    RoaringBitmap overlap = RoaringBitmap.and(this.ebm, otherBsi.keys());
    if (!overlap.isEmpty()) {
        for (int key : overlap) {
            this.remove(key);
        }
    }

    this.ebm.or(otherBsi.keys());

    // 调整切片个数
    if (otherBsi.sliceSize() > this.sliceSize()) {
        resize(otherBsi.sliceSize());
    }

    for (int i = 0; i < otherBsi.sliceSize(); i++) {
        RoaringBitmap otherSlice;
        if (otherBsi instanceof Rbm32BitSliceIndex) {
            otherSlice = ((Rbm32BitSliceIndex) otherBsi).slices[i];
        } else {
            // 对于其他实现，无法直接访问切片，通过逐 key 重建
            otherSlice = new RoaringBitmap();
            for (int key : otherBsi.keys()) {
                int val = (Integer) otherBsi.get(key);
                if ((val & (1 << i)) > 0) {
                    otherSlice.add(key);
                }
            }
        }
        mergeSliceInternal(otherSlice, i);
    }

    this.minValue = minValue(this.ebm);
    this.maxValue = maxValue(this.ebm);
}
```

流程分四步：

1. **前置交集检查**（Bug 5 的修复）：先把重叠 Key 从 this 中删掉，让两个 BSI 的 Key 集合变为不相交，语义上等价于 `Map.putAll` 的覆盖。为什么必须这么做？看下一步的合并算法就明白了。
2. **ebm 直接 OR**：Key 集合求并，一步到位。
3. **逐切片位加法合并**：`instanceof` 快路径直接拿对方切片引用（合并过程只读对方，不修改）；慢路径逐 Key 重建切片，兼容接口的其他实现。
4. **min/max 全量重算**：合并后极值缓存不再单调，直接跑两次贪心消去，简单可靠。

核心是 `mergeSliceInternal`——**用 Bitmap 位运算实现二进制加法**：

```java
private void mergeSliceInternal(RoaringBitmap slice, int sliceIndex) {
    RoaringBitmap carry = RoaringBitmap.and(slice, this.slices[sliceIndex]);
    this.slices[sliceIndex].xor(slice);
    if (!carry.isEmpty()) {
        if (sliceIndex + 1 >= this.sliceSize()) {
            resize(this.sliceSize + 1);
        }
        this.mergeSliceInternal(carry, sliceIndex + 1);
    }
}
```

三行代码对应二进制加法器的完整逻辑：

```
    this.slices[i]   0 1 0 1
  + slice            0 0 1 1     (两个 Key 集合在同一位上"相加")
  --------------------------------
    xor（本位和）     0 1 1 0     不同为 1，相同为 0 —— 正是 1-bit 加法的"和"
    and（进位）       0 0 0 1     两位都为 1 才产生进位 —— 正是 1-bit 加法的"进位"

    进位左移一位（递归到 sliceIndex + 1）继续加，直到没有进位
```

- `xor` 算出本位的和：一个 Key 只在一边出现 → 该位保留；两边都出现或都不出现 → 该位为 0。
- `and` 算出进位：两边都出现（同一个 Key 在两个 BSI 的同一位上都是 1）→ 向高位进 1。
- 进位非空就递归到下一切片继续加，必要时 `resize` 扩位——**加法可能溢出到更高位，就像 255+1 需要第 9 个 bit**。

现在回头理解第 1 步为什么必须删重叠 Key：如果同一个 Key 在两个 BSI 中都有值，`xor` 会把它的位**全部抵消归零**、`and` 产生一堆假进位——算出来的既不是覆盖也不是相加，而是一个不存在的中间态。位加法合并的正确性前提是 **Key 集合不相交**，前置删除正是为了制造这个前提。删完之后，重叠 Key 以对方的值重新"加"进来，效果就是覆盖。

复杂度对比：逐 Key `put` 合并 N 条数据是 O(N × sliceSize) 次单点写；`putAll` 是 sliceSize 次整片 `xor`/`and`，RoaringBitmap 的容器级位运算是 SIMD 友好的批量操作，**分片构建场景下快一个数量级以上**。

### 3.6 极值查询：贪心消去算法

`minValue()` / `maxValue()` 无参版本直接返回缓存字段。带参版本在指定 Key 集合内查询，是 BSI 算法之美的集中体现：

```java
@Override
public Integer maxValue(RoaringBitmap rbm) {
    if (this.isEmpty() || Objects.equals(rbm, null) || rbm.getLongCardinality() == 0) {
        return -1;
    }
    // 指定 Key 与 BSI 中 Key 的交集
    RoaringBitmap keys = RoaringBitmap.and(rbm, ebm);
    if (keys.getLongCardinality() == 0) {
        return -1;
    }
    for (int i = this.sliceSize - 1; i >= 0; i -= 1) {
        RoaringBitmap tmp = RoaringBitmap.and(keys, slices[i]);
        if (!tmp.isEmpty()) {
            keys = tmp;
        }
    }
    // 可能存在多个 Key 拥有最大值
    return getValueInternal(keys.first());
}
```

**max 的贪心消去**：从最高位开始，问"候选集中有没有 Key 在这一位是 1？"——有（`tmp` 非空）就把候选集缩小到这些 Key（高位为 1 的一定比高位为 0 的大），没有就保持不动继续看下一位。sliceSize 轮之后，幸存的 Key 就是最大值持有者（可能多个），取 `first()` 重建值即可。

**min 是完全对称的**，唯一区别是把 `and` 换成 `andNot`：优先保留"这一位为 0"的 Key（高位为 0 的更小），只有在所有候选 Key 该位都是 1 时（`andNot` 结果为空）才被迫接受 1。

一次极值查询 = sliceSize 次 Bitmap 交集运算，与 Key 的基数无关。这就是 BSI 的聚合查询为什么快：**成本只跟"值有几个 bit"有关，不跟"有多少条数据"有关**。

### 3.7 O'Neil 范围查询：一次遍历支撑七种操作

范围查询是 BSI 的核心卖点，实现全部收敛在一个私有方法里：

```java
private RoaringBitmap oNeilRange(Operation operation, Integer value) {
    // 负值检查：与构造器/put 契约一致，值域为非负整数，负数 predicate 属于调用方违约，fail-fast
    if (value < 0) {
        throw new IllegalArgumentException("Value should be non-negative");
    }
    // 边界检查：当 value 超出当前 sliceSize 可表示的范围时，高位会被截断导致错误结果
    int valueBitLength = value == 0 ? 0 : 32 - Integer.numberOfLeadingZeros(value);
    if (valueBitLength > this.sliceSize) {
        // value 大于 BSI 中所有可能的值
        switch (operation) {
            case EQ:
                return new RoaringBitmap(); // 没有值等于 value
            case NEQ:
                return this.ebm.clone();    // 所有值都不等于 value
            case LT:
            case LE:
                return this.ebm.clone();    // 所有值都小于 value
            case GT:
            case GE:
                return new RoaringBitmap(); // 没有值大于 value
            default:
                throw new IllegalArgumentException("");
        }
    }

    RoaringBitmap GT = new RoaringBitmap();
    RoaringBitmap LT = new RoaringBitmap();
    RoaringBitmap EQ = this.ebm; // 静态方法均返回新对象，无需 clone
    // 从高位到低位开始遍历
    for (int i = this.sliceSize - 1; i >= 0; i--) {
        // 第 i 位的值 1或者0
        int bit = (value >> i) & 1;
        if (bit == 1) {
            LT = RoaringBitmap.or(LT, RoaringBitmap.andNot(EQ, this.slices[i]));
            EQ = RoaringBitmap.and(EQ, this.slices[i]);
        } else {
            GT = RoaringBitmap.or(GT, RoaringBitmap.and(EQ, this.slices[i]));
            EQ = RoaringBitmap.andNot(EQ, this.slices[i]);
        }
    }

    switch (operation) {
        case EQ:  return EQ;
        case NEQ: return RoaringBitmap.andNot(this.ebm, EQ);
        case GT:  return GT;
        case LT:  return LT;
        case LE:  return RoaringBitmap.or(LT, EQ);
        case GE:  return RoaringBitmap.or(GT, EQ);
        default:  throw new IllegalArgumentException("");
    }
}
```

**先看两道防御（Bug 3 的修复）**：

- **负值 fail-fast**。BSI 的值域是非负整数，`eq(-5)` 这类调用是违约。早期版本不检查，负数的补码最高位是 1，`(value >> i) & 1` 在高位全取到 1，算法会把它当成一个巨大的正数来比较，**返回的结果完全反转却不报错**——这是最危险的一类 Bug。现在直接抛 `IllegalArgumentException`。
- **边界短路**。查询值的二进制位数超过 sliceSize，意味着它比索引里任何值都大（比如 sliceSize=7 时查 200，`11001000` 有 8 位）。此时若照常循环，高位被截断，结果同样是错的。短路逻辑直接给出数学上正确的答案：EQ/GT/GE 必然空集，NEQ/LT/LE 必然全集（ebm）。注意返回 `ebm.clone()` 而非 ebm 本身——调用方可能对返回值继续做位运算，不能让它碰到内部状态。

**再看主循环（O'Neil 算法本体）**。维护三个集合，语义是"处理完当前位之后"：

- `EQ`：到目前为止与查询值**前缀完全相同**的 Key（初始为 ebm，即全体）；
- `LT`：已经确定**小于**查询值的 Key；
- `GT`：已经确定**大于**查询值的 Key。

从最高位向低位走，每次看查询值当前位是 1 还是 0：

```
查询值当前位 bit = 1：
    EQ 中"当前位为 0"的 Key  →  前缀到此已分胜负，它们更小  →  并入 LT
    EQ 中"当前位为 1"的 Key  →  前缀仍然打平，继续下一位     →  留在 EQ（EQ &= slices[i]）

查询值当前位 bit = 0：
    EQ 中"当前位为 1"的 Key  →  它们更大                    →  并入 GT
    EQ 中"当前位为 0"的 Key  →  继续打平                    →  留在 EQ（EQ &= ~slices[i]）
```

用积分示例验证 `gt(57)`（57 = `0111001`，测试断言结果为 {2,3,7,9}，对应 80、75、63、96）。初始 EQ = ebm = {1..10}，GT、LT 为空，从 i=6 到 i=0 逐位处理（每步用到 1.2 节的切片数据）：

```
i=6 (bit=0):  GT += EQ∩slice[6]={2,3,9}（值≥64 的必然更大）;  EQ={1,4,5,6,7,8,10}
i=5 (bit=1):  LT += EQ∩~slice[5]={1,4,8}（48,19,22 在第5位已落后）; EQ={5,6,7,10}
i=4 (bit=1):  LT += EQ∩~slice[4]={5,10}（1,34 出局）;               EQ={6,7}
i=3 (bit=1):  LT += EQ∩~slice[3]={}（57,63 第3位都是1，仍打平）;   EQ={6,7}
i=2 (bit=0):  GT += EQ∩slice[2]={7}（63 在第2位反超 57）;          EQ={6}
i=1 (bit=0):  GT += EQ∩slice[1]={};                                EQ={6}
i=0 (bit=1):  LT += EQ∩~slice[0]={}（57 第0位是1，继续打平）;      EQ={6}

最终: GT = {2,3,9} ∪ {7} = {2,3,7,9}  ✓ 与测试断言一致（80,75,96,63 都大于 57）
      EQ = {6}                         ✓ 积分恰好等于 57 的用户
      LT = {1,4,5,8,10}                ✓ 积分小于 57 的用户（48,19,1,22,34）
```

一次高位到低位的遍历，**同时**算出 LT/EQ/GT 三个集合，七种操作全部由它们的组合导出：

| 操作 | 结果 |
|---|---|
| `eq(v)` | EQ |
| `neq(v)` | ebm \ EQ |
| `lt(v)` | LT |
| `le(v)` | LT ∪ EQ |
| `gt(v)` | GT |
| `ge(v)` | GT ∪ EQ |
| `between(l, u)` | `ge(l)` ∩ `le(u)` |

`between` 没有走 O'Neil 主循环的 RANGE 分支，而是两次调用后取交集，实现更简单且语义清晰：

```java
@Override
public RoaringBitmap between(Integer lower, Integer upper) {
    RoaringBitmap lowerBitmap = oNeilRange(Operation.GE, lower);
    RoaringBitmap upperBitmap = oNeilRange(Operation.LE, upper);
    RoaringBitmap resultBitmap = lowerBitmap;
    resultBitmap.and(upperBitmap);
    return resultBitmap;
}
```

`containsValue` 也搭了便车——"值是否存在"就是"eq 结果是否非空"：

```java
public boolean containsValue(Integer value) {
    RoaringBitmap bitmap = eq(value);
    return !bitmap.isEmpty();
}
```

最后一个实现细节：32 位版本的 `EQ = this.ebm` **没有 clone**。因为循环里全部使用 `RoaringBitmap.and/or/andNot` **静态方法**，它们返回新对象、不修改入参，ebm 自始至终没被碰过。这个"安全"依赖于 API 风格，到 64 位版本就成了必须 clone 的陷阱（见第 8 章）。

### 3.8 sum：按位贡献求和

"指定 Key 集合的积分总和"不需要还原每个 Key 的值再累加，而是**按位统计贡献**：第 i 位对总和的贡献 = 2^i × (slice[i] ∩ keys 的基数)：

```java
@Override
public Long sum(RoaringBitmap rbm) {
    if (null == rbm || rbm.isEmpty()) {
        return 0L;
    }
    long sum = 0;
    for (int i = 0; i < this.sliceSize; i ++) {
        long sliceValue = 1L << i;
        sum += sliceValue * RoaringBitmap.andCardinality(this.slices[i], rbm);
    }
    return sum;
}
```

两个要点：

- **`1L << i` 而非 `1 << i`**。初版代码就是 `int sliceValue = 1 << i`，sliceSize 超过 31 时 `1 << 31` 溢出为 `Integer.MIN_VALUE`，sum 直接算出天文负数。改成 long 移位后 32 位版本天然安全（64 位版本更是必须）。
- **`andCardinality` 一步到位**。它计算两个 Bitmap 交集的基数而不物化交集对象，省一次内存分配。测试验证：`sum({3,6,8,9}) = 75+57+22+96 = 250`。

### 3.9 序列化体系：四种姿势一个格式

BSI 的序列化布局是自定义的紧凑格式，`serializedSizeInBytes()` 与 `serialize()` 严格一一对应：

```
+----------+----------+-----------+--------------+-------+-------------+------------------+
| minValue | maxValue | sliceSize | runOptimized |  ebm  | sliceSize   | slices[0..n-1]   |
|  4 byte  |  4 byte  |  4 byte   |   1 byte     |  变长  |  4 byte     |  变长 × n        |
+----------+----------+-----------+--------------+-------+-------------+------------------+
```

（64 位版本中 minValue/maxValue 各占 8 字节，其余相同。）

在这个布局之上提供四种读写姿势，覆盖不同使用场景：

| 方法组 | 场景 |
|---|---|
| `serialize(DataOutput)` / `deserialize(DataInput)` | 流式写出（文件、Socket、HDFS） |
| `serialize(ByteBuffer)` / `deserialize(ByteBuffer)` | 堆外内存 / 与 Netty、Kafka 等 ByteBuffer 生态集成 |
| `serialize()` → `byte[]` / `deserialize(byte[])` | 一次性字节数组（缓存 value、RPC payload） |
| `serializedSizeInBytes()` | 预分配缓冲区 |

其中 `byte[]` 版本是 ByteBuffer 版本的薄封装：

```java
@Override
public byte[] serialize() throws IOException {
    byte[] bytes = new byte[this.serializedSizeInBytes()];
    this.serialize(ByteBuffer.wrap(bytes));
    return bytes;
}
```

**ByteBuffer 反序列化有一个必须手动处理的坑**：RoaringBitmap 的 `deserialize(ByteBuffer)` **读取数据后不推进 buffer 的 position**（它通过 mark/reset 实现只读窥探），连续反序列化多个 Bitmap 时必须自己挪 position：

```java
@Override
public void deserialize(ByteBuffer buffer) throws IOException {
    this.clear();
    // 属性
    this.minValue = buffer.getInt();
    this.maxValue = buffer.getInt();
    this.sliceSize = buffer.getInt();
    this.runOptimized = buffer.get() == (byte) 1;
    // ebm
    RoaringBitmap ebm = new RoaringBitmap();
    ebm.deserialize(buffer);
    this.ebm = ebm;
    // 切片：RoaringBitmap 的 ByteBuffer 反序列化不推进 position，需要手动跳过已读字节
    buffer.position(buffer.position() + ebm.serializedSizeInBytes());
    this.sliceSize = buffer.getInt();
    RoaringBitmap[] slices = new RoaringBitmap[this.sliceSize];
    for (int i = 0; i < this.sliceSize; i++) {
        RoaringBitmap rbm = new RoaringBitmap();
        rbm.deserialize(buffer);
        slices[i] = rbm;
        buffer.position(buffer.position() + rbm.serializedSizeInBytes());
    }
    this.slices = slices;
}
```

每次 `rbm.deserialize(buffer)` 之后都要 `buffer.position(position + serializedSizeInBytes())`，否则下一个 Bitmap 会从同一位置开始读，数据全乱。而 `DataInput` 版本没有这个问题——流式读取天然推进，所以两套代码的差别只在 position 管理上。

`deserialize` 入口先调用 `this.clear()` 也值得注意：反序列化是"整体替换"语义，先清掉旧状态（包括 min/max 缓存）再逐字段读入，min/max 直接取持久化时的值，不需要重算。

### 3.10 runOptimize：压缩优化

```java
@Override
public void runOptimize() {
    // ebm 压缩优化
    this.ebm.runOptimize();
    // 切片压缩优化
    for (RoaringBitmap slice : this.slices) {
        slice.runOptimize();
    }
    this.runOptimized = true;
}
```

RoaringBitmap 内部有三种容器（ArrayContainer / BitmapContainer / RunContainer）。`runOptimize()` 尝试把连续区间压缩成 RunContainer——对 BSI 特别有意义：范围写入（比如批量导入连续 user_id）后，切片里往往有大段连续整数，RLE 压缩能显著缩小体积、加速后续位运算。`runOptimized` 标志被序列化持久化，且 resize 时新切片继承（3.2），保证优化状态在整个生命周期一致。

## 4. 实战：用户积分场景完整走一遍

以工程单元测试的示例数据为剧本，把 API 串起来：

```java
Rbm32BitSliceIndex bsi = new Rbm32BitSliceIndex();
// 用户ID(user_id)、积分(score)
Map<Integer, Integer> initMap = new HashMap<>();
initMap.put(1, 48);  initMap.put(2, 80);  initMap.put(3, 75);
initMap.put(4, 19);  initMap.put(5, 1);   initMap.put(6, 57);
initMap.put(7, 63);  initMap.put(8, 22);  initMap.put(9, 96);
initMap.put(10, 34);
for (int key : initMap.keySet()) {
    bsi.put(key, initMap.get(key));
}
```

**基础信息**：

```java
bsi.sliceSize();            // 7   （最大值 96 = 1100000，7 个二进制位）
bsi.getLongCardinality();   // 10  （10 个用户）
bsi.isEmpty();              // false
bsi.get(10);                // 34
bsi.containsKey(10);        // true
bsi.containsKey(11);        // false
bsi.containsValue(48);      // true  （内部走 eq(48)）
bsi.containsValue(81);      // false
```

**覆盖与删除**：

```java
bsi.put(10, 9);             // 覆盖语义：user 10 的积分从 34 改为 9
bsi.get(10);                // 9

int removed = bsi.remove(4); // 19，删除并返回旧值
bsi.containsKey(4);          // false
```

**极值查询**：

```java
bsi.maxValue();             // 96  （缓存，O(1)）
bsi.minValue();             // 1

RoaringBitmap rbm = new RoaringBitmap();
rbm.add(3, 4, 6, 7);        // 只看 user 3/4/6/7
bsi.maxValue(rbm);          // 75  （贪心消去，与基数无关）
bsi.minValue(rbm);          // 19
```

**范围查询**（查询值 57）：

```java
bsi.eq(57).toArray();          // [6]           积分恰好 57
bsi.neq(57).toArray();         // [1,2,3,4,5,7,8,9,10]
bsi.le(57).toArray();          // [1,4,5,6,8,10] 48,19,1,57,22,34
bsi.lt(57).toArray();          // [1,4,5,8,10]
bsi.ge(57).toArray();          // [2,3,6,7,9]    80,75,57,63,96
bsi.gt(57).toArray();          // [2,3,7,9]
bsi.between(57, 83).toArray(); // [2,3,6,7]      80,75,57,63
```

**聚合求和**：

```java
RoaringBitmap keys = RoaringBitmap.bitmapOf(3, 6, 8, 9);
bsi.sum(keys);                 // 250 = 75+57+22+96
```

**分片合并（putAll）**：

```java
Rbm32BitSliceIndex shard1 = new Rbm32BitSliceIndex();
shard1.put(1, 5);
shard1.put(2, 10);

Rbm32BitSliceIndex shard2 = new Rbm32BitSliceIndex();
shard2.put(1, 3);              // key=1 与 shard1 重叠
shard2.put(3, 7);

shard1.putAll(shard2);
shard1.get(1);                 // 3   覆盖语义（Map.putAll 一致）
shard1.get(2);                 // 10
shard1.get(3);                 // 7
shard1.minValue();             // 3
shard1.maxValue();             // 10
```

**序列化往返**：

```java
// ByteBuffer 姿势
ByteBuffer buffer = ByteBuffer.allocate(bsi.serializedSizeInBytes());
bsi.serialize(buffer);
Rbm32BitSliceIndex newBsi = new Rbm32BitSliceIndex();
newBsi.deserialize(ByteBuffer.wrap(buffer.array()));
assertEquals(bsi.getLongCardinality(), newBsi.getLongCardinality());

// byte[] 姿势
byte[] bytes = bsi.serialize();
Rbm32BitSliceIndex restored = new Rbm32BitSliceIndex();
restored.deserialize(bytes);

// DataOutput/DataInput 姿势（写文件/网络流）
DataOutputStream dos = new DataOutputStream(new FileOutputStream("bsi.dat"));
bsi.serialize(dos);
dos.close();
```

**克隆与压缩**：

```java
Rbm32BitSliceIndex copy = bsi.clone();  // 深拷贝：ebm 与每个切片都 clone
bsi.put(11, 38);                         // 修改原索引不影响 copy
copy.getLongCardinality();               // 仍是 10

bsi.runOptimize();                       // 批量导入后压缩为 RunContainer
```

## 5. 64 位版本：Rbm64BitSliceIndex 的三处关键差异

Key 用 long（用户 ID 超过 42 亿）、Value 用 long（金额分单位、大流量计数）时，切换到 `Rbm64BitSliceIndex`（`org.bitmap.longlong` 包）。算法层面与 32 位完全同构——O'Neil、贪心消去、位加法合并、序列化布局一一对应，`sliceSize = 64 - Long.numberOfLeadingZeros(maxValue)` 最多 64 个切片。但 `Roaring64Bitmap` 与 `RoaringBitmap` 的 API 差异制造了三处必须小心处理的坑。

### 5.1 差异一：没有静态位运算方法，实例方法会修改 receiver

`RoaringBitmap` 提供 `RoaringBitmap.and(a, b)` 这样的静态方法，返回新对象、不动入参。而 0.9.23 的 `Roaring64Bitmap` **没有静态的 and / andNot / or / intersects / andCardinality**，只有实例方法，且**实例方法直接修改 receiver**：

```java
// 32 位版本：静态方法，返回新对象
RoaringBitmap keys = RoaringBitmap.and(rbm, ebm);

// 64 位版本：必须先 clone 再调实例方法，否则把入参改了
Roaring64Bitmap keys = rbm.clone();
keys.and(ebm);
```

最典型的后果在 O'Neil 主循环。32 位版本 `EQ = this.ebm` 不 clone 是安全的（静态方法不碰入参）；64 位版本如果照抄：

```java
Roaring64Bitmap EQ = this.ebm;   // 危险！
...
EQ.and(this.slices[i]);          // 实例方法直接把 ebm 改掉了！
```

第一轮循环就会**把内部的存在位图 ebm 削掉一块**，索引永久损坏，且后续所有查询在残缺的 ebm 上进行，错误还会"看起来部分正确"。正确写法：

```java
Roaring64Bitmap EQ = this.ebm.clone();
for (int i = this.sliceSize - 1; i >= 0; i--) {
    int bit = (int) ((value >> i) & 1L);
    if (bit == 1) {
        // LT |= (EQ & ~slices[i])，同时 EQ &= slices[i]
        Roaring64Bitmap eqAndNotSlice = EQ.clone();
        eqAndNotSlice.andNot(this.slices[i]);
        LT.or(eqAndNotSlice);
        EQ.and(this.slices[i]);
    } else {
        // GT |= (EQ & slices[i])，同时 EQ &= ~slices[i]
        Roaring64Bitmap eqAndSlice = EQ.clone();
        eqAndSlice.and(this.slices[i]);
        GT.or(eqAndSlice);
        EQ.andNot(this.slices[i]);
    }
}
```

注意每次"取 EQ 与切片的交/差并入 LT/GT"之前都要先 `EQ.clone()`——因为 `and`/`andNot` 会吃掉 receiver，而 EQ 本身还要继续参与下一轮。**clone 的位置错了不会抛异常，只会静默算错**，这类问题只能靠回归测试兜底。

同理，`sum` 也无法用 `andCardinality` 一步到位，改为 clone + and + getLongCardinality：

```java
for (int i = 0; i < this.sliceSize; i++) {
    long sliceValue = 1L << i;
    // 计算当前切片与指定 key 集合的交集基数
    Roaring64Bitmap intersection = this.slices[i].clone();
    intersection.and(rbm);
    sum += sliceValue * intersection.getLongCardinality();
}
```

### 5.2 差异二：Roaring64Bitmap 0.9.23 的 ByteBuffer 序列化 Bug

32 位版本的 `serialize(ByteBuffer)` 直接逐个 `rbm.serialize(buffer)` 即可。64 位版本不行：**0.9.23 的 `Roaring64Bitmap.serialize(ByteBuffer)` 对空 Bitmap 不推进 position，但 `serializedSizeInBytes()` 却报告 1 字节**——写入字节数与预告的大小对不上，预分配的 buffer 要么剩余脏数据、要么越界。

BSI 里空切片太常见了（clear 之后、稀疏高位切片），这个 Bug 几乎必踩。工程的解法是绕开 ByteBuffer 路径，统一走 DataOutput：

```java
@Override
public void serialize(ByteBuffer buffer) throws IOException {
    // Roaring64Bitmap 0.9.23 对空 bitmap 的 serialize(ByteBuffer) 不推进 position，
    // 但 serializedSizeInBytes() 报告 1 字节，导致写入字节数不一致。
    // 先通过 DataOutput 序列化为字节数组，再写入 ByteBuffer，确保格式正确。
    ByteArrayOutputStream bos = new ByteArrayOutputStream();
    DataOutputStream dos = new DataOutputStream(bos);
    serialize(dos);
    dos.flush();
    byte[] bytes = bos.toByteArray();
    buffer.put(bytes);
}

@Override
public void deserialize(ByteBuffer buffer) throws IOException {
    // 同 serialize，从 ByteBuffer 读取字节数组后通过 DataInput 反序列化
    int remaining = buffer.remaining();
    byte[] bytes = new byte[remaining];
    buffer.get(bytes);
    ByteArrayInputStream bis = new ByteArrayInputStream(bytes);
    DataInputStream dis = new DataInputStream(bis);
    deserialize(dis);
}
```

代价是一次内存中转，换来的是格式绝对正确。顺带的好处：DataOutput 路径没有 3.9 节那个"手动推进 position"的心智负担，读写代码完全对称。**当第三方库的某个 API 有版本级缺陷时，把实现收敛到唯一可靠的路径上，比在每个调用点打补丁更稳。**

> 注意 `deserialize(ByteBuffer)` 读的是 `buffer.remaining()` 全部字节，隐含约定"这个 buffer 里只装了一个 BSI"。如果需要在一个大 buffer 中连续存多个 BSI，应改用 DataInput 姿势或自行管理边界。

### 5.3 差异三：mergeSliceInternal 的进位计算

位加法合并的 64 位版本，逻辑不变，但 carry 必须走 clone + and：

```java
private void mergeSliceInternal(Roaring64Bitmap slice, int sliceIndex) {
    Roaring64Bitmap carry = slice.clone();
    carry.and(this.slices[sliceIndex]);
    this.slices[sliceIndex].xor(slice);
    if (!carry.isEmpty()) {
        if (sliceIndex + 1 >= this.sliceSize()) {
            resize(this.sliceSize + 1);
        }
        this.mergeSliceInternal(carry, sliceIndex + 1);
    }
}
```

顺序上先算 carry（clone+and）、再 `xor` 更新本位——如果反过来先 xor，`slice` 与 `this.slices[sliceIndex]` 的原始状态就被破坏了，carry 无从算起。

此外 `putAll` 的前置交集检查也换了写法（无静态 `and`）：

```java
Roaring64Bitmap overlap = this.ebm.clone();
overlap.and(otherBsi.keys());
if (!overlap.isEmpty()) {
    // 先物化为数组，避免遍历中修改
    for (long key : overlap.toArray()) {
        this.remove(key);
    }
}
```

`toArray()` 物化再遍历是必要的：`remove` 会修改 ebm，虽然 overlap 是 clone 出来的独立对象不受影响，但直接迭代 Roaring64Bitmap 的同时做删除属于危险模式，物化成数组最稳妥。

## 6. 正确性验证：回归测试设计

工程为 32/64 位各配了两套测试：功能测试（`Rbm32BitSliceIndexTest`，40+ 用例）与 Bug 回归测试（`Rbm32BitSliceIndexBugFixTest`）。回归测试的类注释本身就是一部修复史：

```java
/**
 * Rbm32BitSliceIndex Bug 修复回归测试
 *     Bug 1: put 覆盖已有 Key 时 min/max 缓存陈旧（先删后插修复）
 *     Bug 2: put 负值静默损坏（改为抛 IllegalArgumentException）
 *     Bug 3: 负数查询值结果反转（改为抛 IllegalArgumentException）
 *     Bug 4: clear() 后 slices=null 导致序列化 NPE（改为空数组）
 *     putAll 重叠 Key 位加法语义（改为 Map.putAll 覆盖语义）
 */
```

几条有代表性的用例设计：

**覆盖极值的缓存重算**（Bug 1 回归）——覆盖最大值 Key、覆盖最小值 Key、覆盖非极值 Key、覆盖唯一 Key（min==max）、覆盖为相同值、覆盖为 0（边界），六个场景全覆盖：

```java
@Test
public void putOverwriteMaxKeyRecalc() {
    Rbm32BitSliceIndex bsi = new Rbm32BitSliceIndex();
    bsi.put(1, 100);
    bsi.put(2, 200);
    bsi.put(3, 150);
    // 覆盖最大值 Key：200 -> 50，实际最大值应变为 150
    bsi.put(2, 50);
    assertEquals("覆盖最大值 Key 后 maxValue 应重算", 150, (int) bsi.maxValue());
    assertEquals("覆盖后新值成为最小值", 50, (int) bsi.minValue());
    assertEquals(50, (int) bsi.get(2));
    assertEquals(3, bsi.getLongCardinality());
}
```

**负数查询全方法族拦截**（Bug 3 回归）——eq/neq/lt/le/gt/ge/between/containsValue 八个入口逐一断言抛异常，防止未来有人在某个方法上漏加检查：

```java
try { bsi.eq(-5); fail("eq(-5) 应抛异常"); } catch (IllegalArgumentException e) { /* 预期 */ }
try { bsi.between(-5, 10); fail("between(-5,10) 应抛异常"); } catch (IllegalArgumentException e) { /* 预期 */ }
try { bsi.containsValue(-5); fail("containsValue(-5) 应抛异常"); } catch (IllegalArgumentException e) { /* 预期 */ }
```

**clear 后序列化不 NPE**（Bug 4 回归）——clear → serializedSizeInBytes → serialize → runOptimize → deserialize 全链路走一遍，再验证 clear 后能正常重新 put：

```java
@Test
public void clearThenSerializeNoNpe() throws Exception {
    Rbm32BitSliceIndex bsi = new Rbm32BitSliceIndex();
    bsi.put(1, 10);
    bsi.clear();

    int size = bsi.serializedSizeInBytes();
    assertTrue("clear 后 serializedSizeInBytes 应为正数", size > 0);
    byte[] bytes = bsi.serialize();
    bsi.runOptimize();

    Rbm32BitSliceIndex restored = new Rbm32BitSliceIndex();
    restored.deserialize(bytes);
    assertTrue("clear 后序列化再反序列化应为空 BSI", restored.isEmpty());

    // clear 后重新 put 恢复正常
    bsi.put(2, 20);
    assertEquals(20, (int) bsi.get(2));
}
```

**覆盖极值后序列化往返**——把 Bug 1 与序列化体系交叉验证，确保持久化的 min/max 是重算后的正确值：

```java
bsi.put(1, 100); bsi.put(2, 200); bsi.put(3, 150);
bsi.put(2, 50);                      // 覆盖最大值 Key
byte[] bytes = bsi.serialize();
Rbm32BitSliceIndex restored = new Rbm32BitSliceIndex();
restored.deserialize(bytes);
assertEquals(150, (int) restored.maxValue());  // 而不是陈旧的 200
assertEquals(50, (int) restored.minValue());
```

功能测试侧则用第 4 章的积分数据对每个 API 做黄金值断言（`sliceSize==7`、`gt(57)=={2,3,7,9}`、`sum==250`、`serializedSizeInBytes==223` 等）。**"黄金值 + Bug 场景矩阵 + 交叉验证"三层测试**，是这个工程敢在序列化、缓存这类易错区域做重构的底气。

## 7. 适用场景与使用建议

**BSI 适合**：

- Key 是稠密整数（user_id、device_id、订单号映射后的 int/long），Value 是非负整数（积分、余额、时长、计数）；
- 查询模式是"值条件 → Key 集合"，且结果集要继续参与 Bitmap 交并差（比如再和"活跃用户 Bitmap"求交）；
- 分片构建、中心合并的离线/准实时聚合链路（putAll + 序列化天然契合）。

**BSI 不适合**：

- 需要遍历所有 (key, value) 对的场景（`values()` 直接拒绝，逐 Key `get` 也慢）；
- Value 有负数或浮点数（当前契约只支持非负整数；负数需偏移量平移方案，浮点需定点化，都超出本实现范围）；
- Key 极度稀疏且巨大（RoaringBitmap 能扛，但 BSI 相比普通哈希索引没有额外优势）。

**使用建议**：

1. 批量导入后调用 `runOptimize()` 再序列化，体积和查询性能都受益；
2. 分片构建时保证各分片 Key 不相交，`putAll` 走最快的位加法路径；
3. 把 `put`/查询的 `IllegalArgumentException` 当成契约违反处理（上游数据清洗问题），不要 catch 后吞掉;
4. 升级 RoaringBitmap 版本前，先跑通全部 BugFixTest——64 位 API 在版本间变动频繁。

## 8. 踩坑复盘：五个真实 Bug 的修复史

这一章集中复盘工程演进中真实踩过的坑。每个坑都配了回归测试，按"现象 → 根因 → 修复"展开。

### 坑 1：put 覆盖已有 Key，min/max 缓存陈旧

**现象**：`put(2, 200)` 后 `put(2, 50)`，`maxValue()` 仍返回 200，但 `get(2)` 是 50——索引里已经没有 200 了。

**根因**：早期 put 对重复 Key 直接落位（`putValueInternal` 会清掉旧位、写入新位，数据本身是对的），但 min/max 缓存只做单调更新（`value > maxValue` 才更新），**值变小、变大的反向变化不会触发重算**。数据与缓存从此分叉。

**修复**：重复 Key 先调 `remove(key)` 再按纯新增插入。remove 已有"删掉极值时重算缓存"的逻辑，put 复用之后，缓存一致性收敛到一处维护。教训：**同一份状态（极值缓存）的维护逻辑只写一遍，靠组合复用，不要每个写入口自己拼一份**。

### 坑 2：put 负值静默损坏

**现象**：`put(key, -5)` 不报错，之后各种查询结果诡异。

**根因**：-5 的补码是 `0xFFFFFFFB`，`(value & (1 << i)) > 0` 按 32 位全 1 的高位落位——一个"负数"被当成了 40 多亿的无符号数存进切片，值域契约被打破。

**修复**：put 入口 `value < 0` 直接抛 `IllegalArgumentException`，与构造器契约对齐。教训：**位运算对"值的语义"零感知，契约必须在入口用运行时检查守住**，靠注释约定是守不住的。

### 坑 3：负数查询值，结果反转不报错

**现象**：`lt(-5)` 返回了几乎所有 Key（本应是空集），`gt(-5)` 返回空集（本应是全集）。

**根因**：与坑 2 同源——O'Neil 循环里 `(value >> i) & 1` 对负数取到的是补码位，高位全 1，算法把 -5 当成巨大正数比较，大小关系整体反转。这是比坑 2 更隐蔽的版本：**写入侧拦住了负值，查询侧的负数 predicate 还能从八个入口进来**。

**修复**：`oNeilRange` 入口统一 fail-fast，eq/neq/lt/le/gt/ge/between/containsValue 全部收敛到这一个检查点。教训：**防御要做在漏斗最窄处**——七个公开方法背后只有一个私有算法方法，检查一次就够；同理，边界检查（`valueBitLength > sliceSize` 短路）也放在这里。

### 坑 4：clear() 之后序列化 NPE

**现象**：`clear()` 后调 `serialize()` 或 `runOptimize()`，NullPointerException。

**根因**：早期 clear 把 `slices` 置为 `null`，而序列化/优化里都是直接 for-each 遍历。

**修复**：`slices = new RoaringBitmap[0]`。空数组让所有遍历自然跳过，零判空分支。教训：**"空"和"无"是两种状态，集合类字段用空集合表达"空"，把 null 从状态空间里消灭掉**，下游代码能少写一半防御。

### 坑 5：putAll 重叠 Key，位加法语义错乱

**现象**：两个 BSI 有重叠 Key 时 `putAll`，重叠 Key 的值既不是 this 的也不是 other 的，而是一个两者位异或再进位的"缝合值"。

**根因**：`mergeSliceInternal` 的 XOR+进位在 **Key 集合不相交**的前提下才是正确的合并（见 3.5）。Key 重叠时，同一 Key 在两边都有位，XOR 把它们抵消、AND 产生假进位，算出无意义的中间态。

**修复**：合并前置交集检查，重叠 Key 先从 this 中 remove，再走位加法——语义变成与 `Map.putAll` 一致的覆盖，且保住了 XOR 的正确性前提。教训：**复用精巧算法时要连同它的前提条件一起复用**；前提不满足，就先改造输入去满足前提（删重叠），而不是换掉算法。

### 附：两个没进 BugFixTest 但同样真实的坑

- **`1 << i` 整型溢出**：早期 sum 用 `long sliceValue = 1 << i`，右侧先按 int 计算，i ≥ 31 时溢出为负。修复为 `1L << i`。这个属于"一眼看不出来、值域一大必炸"的经典 Java 移位坑。
- **RoaringBitmap ByteBuffer 反序列化不推进 position**（3.9）与 **Roaring64Bitmap 0.9.23 空 Bitmap 序列化不推进 position**（5.2）：同一类问题的两个变体——**第三方库的 ByteBuffer 语义（读完后 position 在哪）必须实测确认，不能想当然**。32 位的解法是手动挪 position，64 位的解法是绕开 ByteBuffer 收敛到 DataOutput 路径。

## 9. 总结

BSI 用"值按位竖切、每位一个 RoaringBitmap"的转置存储，把数值范围查询转化成了 Bitmap 位运算：

| 能力 | 算法 | 复杂度特征 |
|---|---|---|
| 范围查询（7 种操作） | O'Neil 一次遍历同时产出 LT/EQ/GT | O(sliceSize) 次 Bitmap 运算，与基数无关 |
| 极值查询 | 高位贪心消去（and / andNot） | O(sliceSize) 次，与基数无关 |
| 求和 | 按位贡献：Σ 2^i × andCardinality | O(sliceSize) 次，无需还原单值 |
| 分片合并 | mergeSliceInternal 位加法（XOR + 进位递归） | O(sliceSize) 次整片运算，远快于逐 Key put |
| 点查/点写 | 逐切片 contains / add-remove | O(sliceSize) 次单点操作 |

工程实现层面，这一版相比初版文章的核心增量：

1. **契约与防御**：非负值域契约贯穿构造器/put/oNeilRange 三层，负值与越界查询 fail-fast，杜绝"静默算错"；
2. **缓存一致性**：min/max 极值缓存通过"put 先删后插复用 remove 重算逻辑"收敛到单点维护；
3. **putAll 位加法合并**：XOR 算本位和、AND 算进位、递归上移，前置删重叠 Key 保证正确性前提并对齐 Map.putAll 覆盖语义；
4. **完整序列化体系**：DataOutput / ByteBuffer / byte[] 三组姿势一个布局，处理了 RoaringBitmap 两代 API 的 position 推进差异；
5. **64 位扩展**：算法同构，但 Roaring64Bitmap 的实例方法 mutate 语义要求处处 clone，0.9.23 的空 Bitmap ByteBuffer 序列化 Bug 用"收敛到 DataOutput 路径"绕开；
6. **回归测试体系**：五个真实 Bug 各自配场景矩阵（覆盖极值六场景、负查询八入口、clear 全链路），黄金值断言 + 交叉验证兜底重构。

一句话收束：**BSI 的算法是优雅的（O'Neil 一次遍历、位加法三行合并），但工程可靠性来自那些不优雅的部分——入口检查、缓存重算、clone 纪律、空数组代替 null、以及对第三方库 ByteBuffer 语义的实测**。这也是所有底层数据结构实现的共同规律。

完整源码见 [BitSliceIndex 工程](https://github.com/smartsi/BitSliceIndex)。
