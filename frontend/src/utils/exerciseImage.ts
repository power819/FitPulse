/**
 * 动作名 → 标准动作示意图。
 *
 * 纠错结果缺省参考图时，用识别出的动作对应示意图占位，避免写死成某个动作
 * （历史 bug：深蹲结果却显示俯卧撑图）。映射依据 FitPulse-KnowledgeBase 的
 * 15 个动作及别名（manifest.json），前端 public/images/exercises/ 有同名 SVG。
 */

type Rule = readonly [keyword: string, image: string];

// 顺序敏感：别名更具体的放前面，泛化的「深蹲/弓步/划船…」放后面，保证
// 「哑铃深蹲」命中高脚杯深蹲而不是自重深蹲。
const RULES: Rule[] = [
  // 蹲（等长 / 负重变式优先）
  ["高脚杯深蹲", "13-goblet-squat.svg"],
  ["杯式深蹲", "13-goblet-squat.svg"],
  ["哑铃深蹲", "13-goblet-squat.svg"],
  ["靠墙静蹲", "11-wall-sit.svg"],
  ["墙蹲", "11-wall-sit.svg"],
  ["靠墙蹲", "11-wall-sit.svg"],
  ["静蹲", "11-wall-sit.svg"],
  ["自重深蹲", "01-bodyweight-squat.svg"],
  ["徒手深蹲", "01-bodyweight-squat.svg"],
  ["深蹲", "01-bodyweight-squat.svg"],
  ["squat", "01-bodyweight-squat.svg"],
  // 单腿
  ["后撤弓步", "03-reverse-lunge.svg"],
  ["反向弓步", "03-reverse-lunge.svg"],
  ["侧向弓步", "14-lateral-lunge.svg"],
  ["侧弓步", "14-lateral-lunge.svg"],
  ["横向弓步", "14-lateral-lunge.svg"],
  ["侧步蹲", "14-lateral-lunge.svg"],
  ["弓步", "03-reverse-lunge.svg"],
  ["箭步蹲", "03-reverse-lunge.svg"],
  ["lunge", "03-reverse-lunge.svg"],
  // 推
  ["俯卧撑", "04-push-up.svg"],
  ["伏地挺身", "04-push-up.svg"],
  ["跪姿俯卧撑", "04-push-up.svg"],
  ["上斜俯卧撑", "04-push-up.svg"],
  ["push-up", "04-push-up.svg"],
  ["push up", "04-push-up.svg"],
  ["肩上推举", "10-dumbbell-shoulder-press.svg"],
  ["哑铃推举", "10-dumbbell-shoulder-press.svg"],
  ["推举", "10-dumbbell-shoulder-press.svg"],
  ["shoulder press", "10-dumbbell-shoulder-press.svg"],
  // 拉
  ["哑铃划船", "08-dumbbell-row.svg"],
  ["单臂划船", "08-dumbbell-row.svg"],
  ["俯身划船", "08-dumbbell-row.svg"],
  ["划船", "08-dumbbell-row.svg"],
  ["row", "08-dumbbell-row.svg"],
  ["罗马尼亚硬拉", "09-dumbbell-rdl.svg"],
  ["硬拉", "09-dumbbell-rdl.svg"],
  ["rdl", "09-dumbbell-rdl.svg"],
  // 髋主导
  ["臀桥", "02-glute-bridge.svg"],
  ["桥式", "02-glute-bridge.svg"],
  ["bridge", "02-glute-bridge.svg"],
  // 核心
  ["平板支撑", "05-forearm-plank.svg"],
  ["肘撑平板", "05-forearm-plank.svg"],
  ["前臂平板", "05-forearm-plank.svg"],
  ["plank", "05-forearm-plank.svg"],
  ["死虫", "06-dead-bug.svg"],
  ["仰卧对侧伸展", "06-dead-bug.svg"],
  ["dead bug", "06-dead-bug.svg"],
  ["鸟狗", "07-bird-dog.svg"],
  ["四点支撑", "07-bird-dog.svg"],
  ["bird dog", "07-bird-dog.svg"],
  // 心肺
  ["开合跳", "12-jumping-jack.svg"],
  ["jumping jack", "12-jumping-jack.svg"],
  ["登山跑", "15-mountain-climber.svg"],
  ["登山者", "15-mountain-climber.svg"],
  ["俯撑提膝", "15-mountain-climber.svg"],
  ["爬坡跑", "15-mountain-climber.svg"],
  ["mountain climber", "15-mountain-climber.svg"],
];

const IMAGE_ROOT = "/images/exercises/";

/**
 * 返回识别动作对应的标准动作示意图；识别不出（或知识库未覆盖）返回 undefined，
 * 由调用方决定是否展示（不展示好过展示一张错的动作图）。
 */
export function exerciseImage(name: string | undefined | null): string | undefined {
  if (!name) return undefined;
  const lower = name.trim().toLowerCase();
  for (const [keyword, image] of RULES) {
    if (lower.includes(keyword)) return `${IMAGE_ROOT}${image}`;
  }
  return undefined;
}
