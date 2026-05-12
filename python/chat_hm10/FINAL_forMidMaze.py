
#idx_to_

import abc
import csv
import logging
import re
from typing import Optional, Tuple, cast

import requests
import socketio

from hm10_esp32 import HM10ESP32Bridge
import time
import sys
import threading

# fileName = "big_maze_114.csv"
fileName = "medium_maze.csv"
TeamNameOnScoreboard = "Wed_Afternoon_Team5"

testMode = 0 # 1: 測試演算法 (不連藍芽) / 0:藍芽會連接
mode = 3
# mode 1: from idx 1 to 48
# mode 2: follow the right hand rule
# mode 3: use Yu's algorithm to find the optimal path (the order of treasure points is determined by the order in the "order" array) - this mode is not fully implemented yet, and the order array is not finalized yet, so use with caution

# startIdx = 25
# order = [25, 45, 43, 36, 48, 30, 12, 24, 6, 1, 7, 19, 31] # Yu's result

startIdx = 1
order = [9, 7, 10, 12] # Yu's result



allCommands = ""
nowCommand = 0
car_ready_event = threading.Event()
car_received_stop_signal = threading.Event()
doneCnt = 0
# carIsReady = False

# V 記分板區域 -----------------------------------------------------------------

log = logging.getLogger("scoreboard")

class Scoreboard(abc.ABC):
    """
    The Scoreboard class connects to the server socket and enables updating score by sending UID.
    """

    @abc.abstractmethod
    def add_UID(self, UID_str: str) -> Tuple[int, float]:
        """Send {UID_str} to server to update score. Returns (score, time_remaining)."""
        pass

    @abc.abstractmethod
    def get_current_score(self) -> Optional[int]:
        """Fetch current score from server. Returns current score."""
        pass

class ScoreboardFake(Scoreboard):
    """
    Fake scoreboard. Check uid with fakeUID.csv
    """

    def __init__(self, teamname, filepath):
        self.total_score = 0
        self.team = teamname
        log.info(f"Using fake scoreboard!")
        log.info(f"{self.team} is playing game!")

        self._read_UID_file(filepath)

        self.visit_list = set()

    def _read_UID_file(self, filepath: str):
        self.uid_to_score = {}
        with open(filepath, "r") as f:
            reader = csv.reader(f)
            rows = list(reader)
            for row in rows[1:]:
                uid, score = row
                self.uid_to_score[uid] = int(score)
        log.info("Successfully read the UID file!")

    def add_UID(self, UID_str: str) -> Tuple[int, float]:
        log.debug(f"Adding UID: {UID_str}")

        if not isinstance(UID_str, str):
            raise ValueError(f"UID format error! (expected: str) (got: {UID_str})")

        if not re.match(r"^[0-9A-Fa-f]{8}$", UID_str):
            raise ValueError(
                f"UID format error! (expected: 8 hex digits) (got: {UID_str})"
            )

        if UID_str not in self.uid_to_score:
            log.info(f"This UID is not in the list: {UID_str}")
            return 0, 0
        elif UID_str in self.visit_list:
            log.info(f"This UID has been visited: {UID_str}")
            return 0, 0
        else:
            point = self.uid_to_score[UID_str]
            self.total_score += point
            log.info(f"A treasure is found! You got {point} points.")
            self.visit_list.add(UID_str)
            return point, 0

    def get_current_score(self):
        return int(self.total_score)

class ScoreboardServer(Scoreboard):
    """
    The Scoreboard class connects to the server socket and enables updating score by sending UID.
    """

    def __init__(self, teamname: str, host=f"http://localhost:3000", debug=False):
        self.teamname = teamname
        self.ip = host

        log.info(f"{self.teamname} wants to play!")
        log.info(f"connecting to server......{self.ip}")

        # create socket.io instance and connect to server
        self.socket = socketio.Client(logger=debug, engineio_logger=debug)
        self.socket.register_namespace(TeamNamespace("/team"))
        self.socket.connect(self.ip, socketio_path="scoreboard.io")
        self.sid = self.socket.get_sid(namespace="/team")

        # start game
        log.info("Game is starting.....")
        self._start_game(self.teamname)

    def _start_game(self, teamname: str):
        payload = {"teamname": teamname}
        res = self.socket.call("start_game", payload, namespace="/team")
        log.info(res)

    def add_UID(self, UID_str: str) -> Tuple[int, float]:
        """Send {UID_str} to server to update score. Returns nothing."""
        log.debug(f"Adding UID: {UID_str}")

        if not isinstance(UID_str, str):
            raise ValueError(f"UID format error! (expected: str) (got: {UID_str})")

        if not re.match(r"^[0-9A-Fa-f]{8}$", UID_str):
            raise ValueError(
                f"UID format error! (expected: 8 hex digits) (got: {UID_str})"
            )

        res = self.socket.call("add_UID", UID_str, namespace="/team")
        if not res:
            log.error("Failed to add UID")
            return 0, 0
        res = cast(dict, res)
        message = res.get("message", "No message")
        score = res.get("score", 0)
        time_remaining = res.get("time_remaining", 0)
        log.info(message)
        return score, time_remaining

    def get_current_score(self) -> Optional[int]:
        try:
            log.debug(f"{self.ip}/current_score?sid={self.sid}")
            res = requests.get(self.ip + "/current_score", params={"sid": self.sid})
            return res.json()["current_score"]
        except Exception as e:
            log.error(f"Failed to fetch current score: {e}")
            return None

class TeamNamespace(socketio.ClientNamespace):
    def on_connect(self):
        client = cast(socketio.Client, self.client)
        log.info(f"Connected with sid {client.get_sid(namespace='/team')}")

    def on_UID_added(self, message):
        log.info(message)

    def on_disconnect(self):
        log.info("Disconnected from server")

# ^ ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

# V Blue tooth 區 ----------------------------------------------------------------

PORT = 'COM8' #left close to me one is COM8
EXPECTED_NAME = 'whatevercar'

if testMode == 0:
    bridge = HM10ESP32Bridge(port=PORT) 

""" PC -> Car : fblr FBLR s """
""" Car -> PC : !d one / !r !e U<uid> """

def background_listener(bridge):
    global allCommands, nowCommand
    global scoreboard
    global doneCnt
    while True:
        msg = bridge.listen()
        if msg:
            print(f"\n[HM10]: {msg}")
            while len(msg) > 0:
                if msg.startswith("#"):
                    break
                if(msg.startswith("!d")):
                    doneCnt += 1
                    print("Car done the " + str(nowCommand - 3) + "th command")
                    if nowCommand >= len(allCommands):
                        print("ALL CMD SENT")
                    else:
                        print("Car should be doing the " + str(nowCommand - 2) + "th command - " + allCommands[nowCommand - 2] + " right now!", end="\n", flush=True)
                        bridge.send(allCommands[nowCommand])

                    nowCommand += 1
                elif msg.startswith("!r"):
                    car_ready_event.set()
                    # print("CAR IS READY!")
                elif msg.startswith("!e"):
                    print("CAR ENCOUNTERED AN ERROR - cmdQueue is empty!")
                elif msg.startswith("U"):
                    try:
                        score, time_remaining = scoreboard.add_UID(msg[1:9] ) # msg[1:9] 
                        print("sent uid <" + msg[1:9] + "> to server, and got " + str(score) + " points at " + str(time_remaining) + " sec left.")
                    except Exception as e:
                        print(f"Error occurred while adding UID: {e}")
                    msg = msg[7:]
                msg = msg[2:]
            # print("[Cmd]: ", end="", flush=True)
        time.sleep(0.1)

# 1. Configuration Check
# current_name = bridge.get_hm10_name()
# if current_name != EXPECTED_NAME:
#     print(f"Target mismatch. Current: {current_name}, Expected: {EXPECTED_NAME}")
#     print(f"Updating target name to {EXPECTED_NAME}...")
    
#     if bridge.set_hm10_name(EXPECTED_NAME):
#         print("✅ Name updated successfully. Resetting ESP32...")
#         bridge.reset()
#         # Re-init after reset
#         bridge = HM10ESP32Bridge(port=PORT)
#     else:
#         print("❌ Failed to set name. Exiting.")
#         sys.exit(1)

# 2. Connection Check
if testMode == 0:
    status = bridge.get_status()
    if status != "CONNECTED":
        print(f"⚠️ ESP32 is {status}. Please ensure HM-10 is advertising. Exiting.")
        sys.exit(0)

    print(f"✨ Ready! Connected to {EXPECTED_NAME}")
    threading.Thread(target=background_listener, args=(bridge,), daemon=True).start()


# ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

dir = [[0, -1], [-1, 0], [0, 1], [1, 0]] #NSWE => NWSE : 0123
n, m = 0, 0
treasurePoints = []
crossRoadPoints = []
startPoint = 0
startDir = 0



def idx_to_xy(idx):
    x = n - 1 - ((idx - 1) // m) # 取得x座標
    y = m - 1 - (idx - 1) % m # 取得y座標
    return [x, y]

def how_to_rotate(nowDir, targetDir):

    if nowDir == targetDir:
        return "f"
    elif (nowDir + 1) % 4 == targetDir:
        return "l"
    elif (nowDir + 2) % 4 == targetDir:
        return "b"
    elif (nowDir + 3) % 4 == targetDir:
        return "r"
    else:
        print("Error: Invalid direction")
        return False

def print_maze(mazee):
    for j in range(m):
        for i in range(n):
            print(mazee[i][j], end=" ") # 印出maze陣列
        print()

def bfs(start, end, mazee):
    # print(start, end)
    visited = [[False for __ in range(m)] for _ in range(n)] # 建立一個空的visited陣列
    queue = [[[(start)[0], (start)[1]],[]]] # 建立一個queue，初始值為起點
    visited[(start)[0]][(start)[1]] = True # 將起點標記為已訪問
    while len(queue) > 0: # 當queue不為空時
        nowNode = queue.pop(0) # 取出queue的第一個元素
        # print(nowNode)
        x, y = (nowNode[0]) # 取出queue的第一個元素
        if x == end[0] and y == end[1]: # 如果當前座標等於終點，則返回True
            return nowNode[1] + [nowNode[0]] # 返回路徑
        for i in [0, 1, 3, 2]: # 從0到3，分別代表NWSE的方向
            # print(x, y, i in maze[x][y])
            if i in mazee[x][y]: # 如果當前方向
                new_x = x + dir[i][0] # 計算新的x座標
                new_y = y + dir[i][1] # 計算新的y座標
                if 0 <= new_x and new_x < n and 0 <= new_y and new_y < m and not visited[new_x][new_y]: # 如果新的座標在範圍內且未訪問過
                    visited[new_x][new_y] = True # 將新的座標標記為已訪問
                    queue.append([[new_x, new_y], nowNode[1] + [nowNode[0]]]) # 將新的座標加入queue
    return False # 如果queue為空，則返回False

def get_dir_array(points, nowDir, treasurePoints):
    ret = ""
    for i in range(len(points) - 1):
        dx = points[i + 1][0] - points[i][0] # 計算x座標的差值
        dy = points[i + 1][1] - points[i][1] # 計算y座標的差值
        if dx == 0 and dy == -1: # 如果y座標的差值為-1，則方向為上
            dirr = 0
        elif dx == 0 and dy == 1: # 如果y座標的差值為1，則方向為下
            dirr = 2
        elif dx == -1 and dy == 0: # 如果x座標的差值為-1，則方向為左
            dirr = 1
        elif dx == 1 and dy == 0: # 如果x座標的差值為1，則方向為右
            dirr = 3
        else:
            print("Error: Invalid direction") # 如果方向無效，則輸出錯誤訊息
            return False
        ans = how_to_rotate(nowDir, dirr) # 計算如何旋轉，並將結果加入ret字串
        if points[i + 1] in treasurePoints: # 如果下一個點和當前點不同，則將ans加入ret字串
            ret += ans.upper()
        else:
            ret += ans.lower()
            
        nowDir = dirr # 更新當前方向

    return ret



#取得迷宮的長寬，並建立一個空的maze陣列
f = open(fileName, "r") # 開啟maze.csv檔案
f.readline() # 讀取第一行
for i in f.readlines(): # 讀取每一行
    j = i.split(",") # 將每行以逗號分隔成一個列表
    if j[3] != "": # 如果第四個元素不為空，則更新m的值
        m = max(int(j[3]) - int(j[0]), m) # 更新m的值
    n = max(n, int(j[0])) # 更新n的值
n = n // m
f.close() # 關閉檔案
print("Loading a maze with dimensions:", n, "x", m)
maze = [[[] for _ in range(m)] for _ in range(n)] # 建立一個空的maze陣列 每個元素都是一個包含四個0的陣列，分別代表NSWE的牆壁，且 (x,y) = (0,0) 是左上角 

#將迷宮的連接資訊存入maze陣列
f = open(fileName, "r") # 開啟maze.csv檔案
f.readline() # 讀取第一行
for i in f.readlines(): # 讀取每一行
    # print(i)
    j = i.split(",") # 將每行以逗號分隔成一個列表
    x, y = idx_to_xy(int(j[0])) # 取得x, y座標
    # print(int(j[0]), x, y)
    for k in range(1, 5): # 從1到4，分別代表NSWE
        if len(j[k]) != 0 :
            maze[x][y].append([0, 2, 1, 3][ k - 1 ]) # 將值存入maze陣列
    if len(maze[x][y]) == 1: # 如果maze陣列的元素只有一個值，則將該值加入treasurePoints陣列
        treasurePoints.append([x, y])
    elif len(maze[x][y]) > 2: # 如果maze陣列的元素有三個以上的值，則將該值加入crossRoadPoints陣列
        crossRoadPoints.append([x, y])
    # print(int(j[0]), maze[x][y]) # 印出座標的值

# startPoint = treasurePoints[0]
# startDir = maze[startPoint[0]][startPoint[1]][0] # 起點的方向為maze陣列中該元素的第一個值
startPoint = idx_to_xy(startIdx)
startDir = maze[startPoint[0]][startPoint[1]][0] # 起點的方向為maze陣列中該元素的第一個值

print("Maze loaded------------------")
print("Start point:", startPoint)
print("Start direction:", ['North', 'West', 'South', 'East'][startDir])
print("Treasure points:", treasurePoints)
print("Crossroad points:", crossRoadPoints)
print("MAZE ARRAY:")
print_maze(maze)
print("-----------------------------\n")


path = [startPoint]
iterPoint = startPoint.copy()
iterDir = startDir
allCommands = ""


if mode == 1:
#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~ BFS 專區
    cost_f, cost_b, cost_l, cost_r = 1.0, 3.0, 1.5, 1.5 # 前、後、左、右的成本
    if startPoint in treasurePoints:
        treasurePoints.remove(startPoint) # 如果起點在treasurePoints陣列中，則將其移除
        print("now treasure points:", treasurePoints)


    for i in range(len(treasurePoints)): # 對於每一個treasurePoints陣列中的元素
        path += bfs(iterPoint, treasurePoints[i], maze)[1:] # 計算從起點到該元素的路徑
        if path == False: # 如果路徑為False，則輸出錯誤訊息
            print("Error: No path found from start point to treasure point", treasurePoints[i])
        iterPoint = treasurePoints[i] # 更新iterPoint為該元素   
        

    print("path:", path)
    allCommands = get_dir_array(path, startDir, treasurePoints) # 計算從起點到該元素的指令，並將結果加入allCommands字串
    print("allCommands:", allCommands)
#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~ Mode 2
elif mode == 2:
    if startPoint in treasurePoints:
        treasurePoints.remove(startPoint) # 如果起點在treasurePoints陣列中，則將其移除
        print("now treasure points:", treasurePoints)

    copyTreasurePoints = treasurePoints.copy()

    while len(copyTreasurePoints) > 0:

        if ((iterDir + 3) % 4) in maze[iterPoint[0]][iterPoint[1]]:
            iterPoint[0] += dir[(iterDir + 3) % 4][0]
            iterPoint[1] += dir[(iterDir + 3) % 4][1]
            iterDir = (iterDir + 3) % 4
            path.append(iterPoint.copy())
        elif ((iterDir + 0) % 4) in maze[iterPoint[0]][iterPoint[1]]:
            iterPoint[0] += dir[(iterDir + 0) % 4][0]
            iterPoint[1] += dir[(iterDir + 0) % 4][1]
            iterDir = (iterDir + 0) % 4
            path.append(iterPoint.copy())
        elif ((iterDir + 1) % 4) in maze[iterPoint[0]][iterPoint[1]]:
            iterPoint[0] += dir[(iterDir + 1) % 4][0]
            iterPoint[1] += dir[(iterDir + 1) % 4][1]
            iterDir = (iterDir + 1) % 4
            path.append(iterPoint.copy())
        elif ((iterDir + 2) % 4) in maze[iterPoint[0]][iterPoint[1]]:
            iterPoint[0] += dir[(iterDir + 2) % 4][0]
            iterPoint[1] += dir[(iterDir + 2) % 4][1]
            iterDir = (iterDir + 2) % 4
            path.append(iterPoint.copy())
        else:
            print("Error: This is impossible!")

        if iterPoint in copyTreasurePoints:
            copyTreasurePoints.remove(iterPoint)

        # print("iterPoint:", iterPoint, "iterDir:", ['North', 'West', 'South', 'East'][iterDir])
        # print("Path so far:", path)
        # time.sleep(0.5)

    allCommands = get_dir_array(path, startDir, treasurePoints) # 計算從起點到該元素的指令，並將結果加入allCommands字串
    print("path:", path)
    print("allCommands:", allCommands)
#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~ mode 3
elif mode == 3:

    if startPoint in treasurePoints:
        treasurePoints.remove(startPoint) # 如果起點在treasurePoints陣列中，則將其移除
        print("now treasure points:", treasurePoints)

    for i in order:
        path += bfs(iterPoint, idx_to_xy(i), maze)[1:] # 計算從起點到該元素的路徑
        if path == False: # 如果路徑為False，則輸出錯誤訊息
            print("Error: No path found from start point to treasure point", idx_to_xy(i))
        iterPoint = idx_to_xy(i) # 更新iterPoint為該元素

    allCommands = get_dir_array(path, startDir, treasurePoints) # 計算從起點到該元素的指令，並將結果加入allCommands字串
    print("path:", path)
    print("allCommands:", allCommands)

#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~ 




# temp = allCommands
# allCommands = temp + ("blffrb" + temp[1:]) * 9
# allCommands = "frbfblbfbrbfblbfbrbfblbfbrbfblbfb"
# allCommands = "frblbrblbrblbrblbrblbrblbrblbrblbrb"
# allCommands = "fflllrblrrrfbflllrblrrrfbflllrblrrrfbflllrblrrrfbflllrblrrrfb"


print("\nCommands(", len(allCommands), ") to reach the treasure : ", allCommands, "\n")

print("Sending init command to the car... ", end="\n", flush=True)
bridge.send("init") # 傳送指令給車子，告訴車子準備好接收指令了
car_ready_event.wait() # 等待車子準備好
print("Car sent ready signal !\n")

input("Press Enter to start sending commands to the car...") # 等待使用者按下Enter鍵，才開始傳送指令給車子
scoreboard = ScoreboardServer(TeamNameOnScoreboard, "http://140.112.175.18") #連線到記分板伺服器
print("Connected to scoreboard server!\n")
print("Game Start !\n")

print("Sending first 3 commands to the car...\n")
bridge.send(allCommands[:3]) # 先將前3個指令傳送給車子
nowCommand = 3 # 更新目前指令的索引
print("Car should be doing the 0th command - " + allCommands[0] + " right now!")


try:
    while doneCnt < len(allCommands):
        time.sleep(0.5)
except (KeyboardInterrupt, EOFError):
    pass

print("\nWhole process completed.")