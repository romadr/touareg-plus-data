"""Camera types and flags for the full OpenSpeedcam export."""
CAMERAS = {1:'SC', 3:'RL', 10:'DM', 11:'BL', 12:'VD', 23:'DP'}
CAMERA_TAGS = set(CAMERAS.values()) | {'PT','WC','PC','SS','MK','BX','LC','MC','PK','CP','OC'}
# Zero-based offsets in the extended OpenSpeedcam Strelka export. Checked
# against matching point IDs and explicit boolean fields in the public cards.
FLAGS = {0:'inBack',3:'laneMovement',4:'parkingControl',6:'pedestrians',7:'rows',
         8:'markings',9:'stopLine',10:'bSpeed',11:'stopSign',12:'overtaking',
         13:'laneOT',15:'checkOnDB',16:'weight_control',23:'integrated',37:'paymentcontrol'}


def camera_kind(source, model, flags):
    # One primary warning per device and direction, not one per set bit.
    if source==1:
        for bit, tag in ((11,'SS'),(6,'PC'),(12,'OC'),(8,'MK'),(3,'LC'),(7,'LC'),(15,'MC')):
            if flags[bit]=='1':
                return tag
        if model=='Ящик антивандальный':
            return 'BX'
    if source==12:
        if model=='Платон':
            return 'PT'
        if flags[4]=='1':
            return 'PK'
        if flags[37]=='1':
            return 'CP'
        if flags[6]=='1':
            return 'PC'
        if flags[8]=='1':
            return 'MK'
    if source==23 and flags[16]=='1':
        return 'WC'
    return CAMERAS[source]


# The RL tag still controls the approach geometry and the driver's switch.
# A speed is stored separately, only with bSpeed. StopLine differs from StopSign.
def junction_controls(flags):
    return ((1 if flags[9]=='1' else 0) | (2 if flags[8]=='1' else 0)
            | (4 if flags[3]=='1' or flags[7]=='1' else 0)
            | (8 if flags[6]=='1' else 0) | (16 if flags[4]=='1' else 0)
            | (32 if flags[13]=='1' else 0))


def warning_ranges(front, back, mode):
    # Only mode 2 has a second approach. Mode 3's tail is a tracking length.
    if 0 < front < 25:
        front = 200
    if mode == 2 and 0 < back < 25:
        back = 200
    return front, back
