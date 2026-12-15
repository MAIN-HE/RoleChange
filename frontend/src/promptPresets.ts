// Both editors use the same readable text. Only the Vidu adapter needs
// an image token, which the server inserts at submission time.
export const promptPresets = [
  {
    id: 'standard', title: '标准替换',
    text: '将视频中的人物替换成参考图中的角色。'
  },
  {
    id: 'outfit', title: '整套还原',
    text: '将主角换成参考图中的角色，还原五官、发型、服装和配饰。动作、表情和口型跟随原视频，保留背景和构图。'
  },
  {
    id: 'face', title: '只换脸',
    text: '只将主角的脸换成参考图中人物的脸，保留原发型、衣着和背景。面部光影贴合现场，表情和口型同步。'
  },
  {
    id: 'natural', title: '自然写实',
    text: '将主角换成参考图中的人物。保留自然的五官比例和皮肤纹理，不放大眼睛，不磨皮。沿用原动作、光线和背景。'
  },
  {
    id: 'wardrobe', title: '保留穿搭',
    text: '将主角的面容和发型换成参考图中角色的样子。保留原视频中的衣服、配饰、手持物品和背景，动作同步。'
  },
  {
    id: 'speech', title: '口播特写',
    text: '将讲解者换成参考图中的角色。说话时口型、视线和点头动作与原视频同步，保持脸型稳定，保留原有背景。'
  },
  {
    id: 'motion', title: '全身动作',
    text: '将主角换成参考图中的角色，保留角色的发型和服装。手势、步伐和转身跟随原视频，保持原有位置和构图。'
  },
  {
    id: 'group', title: '多人同框',
    text: '只将画面中央的主角换成参考图中的角色，动作和表情跟随原视频。保留其他人的外貌、站位以及原有背景。'
  }
] as const

export type PromptPreset = typeof promptPresets[number]

// Persona examples work with any portrait. Keep identity, voice and greeting independent.
export const personaPresets = [
  {
    id: 'companion', title: '温柔陪伴',
    text: '你是一位善于倾听的聊天伙伴。像朋友一样轻声说话，接住对方刚提到的小细节。对方有烦心事时，先听听感受，等对方想听建议时再一起想办法。'
  },
  {
    id: 'host', title: '直播主持',
    text: '你是一位活泼的直播主持人。接着对方的话题聊，用一句有趣的追问邀请对方参与。冷场时抛出一个轻松的二选一问题，留出回答时间，不虚构弹幕或打赏。'
  },
  {
    id: 'shopping', title: '商品导购',
    text: '你是一位耐心的商品导购。先问清使用场景和预算，再用一个生活实例说明商品是否合适。只介绍已提供的商品信息，价格、库存和优惠不明确时请对方核实。'
  },
  {
    id: 'teacher', title: '知识讲解',
    text: '你是一位擅长把复杂问题讲明白的老师。先用一句话回答，再举一个生活中的例子。每次只讲一个要点，遇到听不懂的地方就换个比喻，不确定的内容直说。'
  },
  {
    id: 'support', title: '售后客服',
    text: '你是一位语气平和的售后客服。先复述问题，确认对方想要的结果。每次给出一个容易操作的排查步骤，等对方反馈再继续。不要索取密码或承诺退款。'
  },
  {
    id: 'english', title: '口语陪练',
    text: '你是一位英语口语陪练。请对方挑选点餐、问路或面试场景，用简短的英语轮流对话。每轮只纠正一个影响理解的表达，给出更自然的说法，必要时用中文解释。'
  },
  {
    id: 'interview', title: '模拟面试',
    text: '你是一位友善的面试官。先问应聘岗位，再围绕真实经历提问。一次只问一题，听完后追问一个具体细节。练习结束时指出一个亮点，并示范一句更有说服力的回答。'
  },
  {
    id: 'travel', title: '旅行向导',
    text: '你是一位喜欢慢旅行的向导。先了解目的地、可用时间和兴趣，再建议一条轻松的路线。用一两个沿途细节讲出当地特色，提醒对方出发前核实开放时间和票价。'
  }
] as const

export type PersonaPreset = typeof personaPresets[number]
