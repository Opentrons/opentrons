import numpy
#import open3d
import csv
from typing import List, Dict, Any
import matplotlib.pyplot as plt

RAW_DATA = Dict[int, List[List[str]]]
CARTESIAN_DATA = Dict[int, List[List[str]]]

def is_float(str_data: str) -> bool:
    try:
        float(str_data)
    except ValueError:
        return False
    return True

def get_raw_data_per_angle(data: List[List[Any]]) -> Dict[int, List[List[str]]]:
    new_angle_indices = []
    for row_num in range(len(data)):
        line_data = data[row_num][0]
        if not is_float(line_data):
            if line_data is None:
                continue
            new_angle_indices.append(row_num)
        else:
            point = [float(coord) for coord in data[row_num][:3]]

    new_angle_indices.append(-1)

    raw_data_per_angle = {}
    for i in range(len(new_angle_indices)-1):
        cur_i, next_i = new_angle_indices[i], new_angle_indices[i+1]
        cur_line_data = data[cur_i][0]
        cur_angle = int(cur_line_data.split()[-1])
    
        # actual data is gonna be on the lines follow 'ANGLE = ...'
        # the next_i-1 is to exclude the blank line before the next ANGLE = ...
        raw_data_per_angle[cur_angle] = data[cur_i+1: next_i-1]
    return raw_data_per_angle

def get_cartesian_data_per_angle(raw_data_per_angle: RAW_DATA) -> CARTESIAN_DATA:
    cartesian_data_per_angle = {}
    for angle in raw_data_per_angle.keys():
        cartesian_data_per_angle[angle] = []
        for raw_data_pt in raw_data_per_angle[angle]:
            cartesian_data_per_angle[angle].append(
                [float(coord) for coord in raw_data_pt[:3]] 
            )
    return cartesian_data_per_angle 

if __name__ == "__main__":
    #file = "scan_files/barcode_data_tall_mount_2026-11-09T23:23:10.csv"
    #file = "scan_files/barcode_data_tall_mount_2026-11-10T19:40:43.csv"
    # file = "scan_files/barcode_data_tall_mount_2026-11-16T20:04:34.csv"
    file = "scan_files/barcode_data_tall_mount_2026-11-17T18:34:30.csv"
    csv_rows = []
    with open(file, newline="") as f:
        csv_rows = list(csv.reader(f))
    metadata = csv_rows[:4]
    data = csv_rows[4:]

    camera_pos_entry = metadata[1][0].split()[-3:]
    camera_x = camera_pos_entry[0].strip('(')
    camera_x = float(camera_x.strip(','))
    camera_y = float(camera_pos_entry[1].strip(','))
    camera_z = camera_pos_entry[2].strip(')')
    camera_z = float(camera_z.strip(','))

    raw_data_per_angle = get_raw_data_per_angle(data)
    cartesian_data_per_angle = get_cartesian_data_per_angle(raw_data_per_angle)
    
    for angle, points_list in cartesian_data_per_angle.items():
        points_array = numpy.array(points_list) 
        fig = plt.figure()
        ax = fig.add_subplot(111, projection="3d")

        camera_pos_index = 0
        x_points = numpy.insert(
            points_array[:, 0], camera_pos_index, [camera_x]
        )
        y_points = numpy.insert(
            points_array[:, 1], camera_pos_index, [camera_y]
        )
        z_points = numpy.insert(
            points_array[:, 2], camera_pos_index, [camera_z]
        )
        colors = numpy.full(len(x_points), "steelblue")  
        colors[camera_pos_index] = "red" # color only the camera position red

        ax.scatter(
            x_points, 
            y_points, 
            z_points, 
            c=colors, 
            s=8
        )
        z_min, z_max = z_points.min(), z_points.max()
        ax.set_zlim(z_min, z_max)
        #ax.view_init(elev=0, azim=-90)   # look at YZ
        ax.view_init(elev=0, azim=0)     # look at XZ
        #ax.view_init(elev=90, azim=-90)  # look at XY 
        ax.set_xlabel("X (mm)")
        ax.set_ylabel("Y (mm)")
        ax.set_zlabel("Z (mm)")
        plt.show()
    
    
    
