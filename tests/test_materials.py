"""Legacy question fixtures for cache/validation compatibility tests only."""
# Questions, not invented news or factual claims. They remain available offline.
SEEDS = [
    {'id': 'seed-design', 'title': '设计与选择', 'text': '如果一种工具必须让第一次接触它的人无需说明书就能使用，你会如何设计？', 'domain': '设计'},
    {'id': 'seed-science', 'title': '科学与证据', 'text': '当两个解释都符合已有观察时，你会设计怎样的实验来区分它们？', 'domain': '科学方法'},
    {'id': 'seed-history', 'title': '历史与偶然', 'text': '如果重来一次，一段历史会在多大程度上沿着同样的方向发展？', 'domain': '历史'},
    {'id': 'seed-game', 'title': '游戏与乐趣', 'text': '如果一个游戏不允许升级、打分和排名，你会用什么让玩家愿意再玩一次？', 'domain': '游戏'},
    {'id': 'seed-maker', 'title': '动手与改造', 'text': '如果只用家里已经有的东西，你最想解决哪个每天都会遇到的小麻烦？', 'domain': '动手'},
    {'id': 'seed-product', 'title': '产品与取舍', 'text': '如果把一个常用软件的功能删掉一半，哪些东西反而会更好用？', 'domain': '产品'},
    {'id': 'seed-city', 'title': '城市与观察', 'text': '同一条街上，两家卖相同东西的小店，为什么你总是更愿意走进其中一家？', 'domain': '日常观察'},
    {'id': 'seed-create', 'title': '创作与表达', 'text': '如果把一件普通小事拍成十秒的短片，你会留下哪个瞬间让别人想看完？', 'domain': '创作'},
    {'id': 'seed-business', 'title': '小生意与需求', 'text': '如果你只能服务十个用户，你会为他们做什么，让他们主动推荐给朋友？', 'domain': '创业'},
    {'id': 'seed-sound', 'title': '声音与听觉', 'text': '同一首歌，为什么在浴室、房间和户外听起来不同？声音如何与空间相互作用？', 'domain': '声音'},
    {'id': 'seed-color', 'title': '颜色与光', 'text': '一件衣服在商店与家里看起来颜色不同，应该怎样理解光源、物体和视觉的关系？', 'domain': '视觉'},
    {'id': 'seed-food', 'title': '食物与发酵', 'text': '面团怎样变成有气孔的面包？温度、时间和微生物各起什么作用？', 'domain': '食物'},
    {'id': 'seed-map', 'title': '地图与尺度', 'text': '把球面的地球画到平面上，需要作出哪些取舍？不同地图适合回答什么问题？', 'domain': '地理'},
    {'id': 'seed-material', 'title': '材料与触感', 'text': '同一房间里的金属与木头摸起来不同，触感能直接告诉我们物体的温度吗？', 'domain': '材料'},
    {'id': 'seed-language', 'title': '语言与文字', 'text': '不同文字为什么有不同的书写方向？历史、书写工具和阅读习惯如何相互影响？', 'domain': '语言'},
    {'id': 'seed-biology', 'title': '植物与生长', 'text': '种子如何在没有眼睛的情况下确定生长方向？植物会响应哪些环境信号？', 'domain': '生物'},
    {'id': 'seed-animation', 'title': '动画与运动', 'text': '一张张静止的图片怎样让人看见运动？帧率与动作节奏分别影响什么？', 'domain': '动画'},
    {'id': 'seed-life', 'title': '生活与时间', 'text': '如果一天里最有价值的十分钟不能用产出来衡量，你会如何选择？', 'domain': '生活'},
]
SEEDS = [{**x, 'source': '常青探索题库', 'url': '', 'published': '', 'fetchedAt': '', 'seed': True} for x in SEEDS]

