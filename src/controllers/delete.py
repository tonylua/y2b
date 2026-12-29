import os
from flask import redirect, url_for, flash
from utils.db import VideoDB


def delete_video_and_related_files(video_id):
    db = VideoDB()
    record = db.read_video(video_id)
    path = record['save_path']
    id_to_match = record['origin_id']

    try:
        # 删除指定路径的文件
        if os.path.exists(path):
            os.remove(path)
            print(f'已删除 {video_id} : {path}')

        # 获取 path 所在目录，删除文件名中包含 origin_id 的相关文件
        directory = os.path.dirname(path)
        if os.path.exists(directory):
            for filename in os.listdir(directory):
                if id_to_match in filename:
                    file_path = os.path.join(directory, filename)
                    if os.path.isfile(file_path):
                        os.remove(file_path)
                        print(f'已删除与 {id_to_match} 相关的文件: {file_path}')

        db.delete_video(video_id)
        print(f'数据库中关于 {video_id} 的记录已删除')
    except Exception as e:
        print(f'删除失败: {e}')
        raise


def delete_controller(session, video_id):
    try:
        delete_video_and_related_files(video_id)
        flash('删除成功', 'success')
    except Exception as e:
        flash(f'删除失败: {e}', 'danger')
    return redirect(url_for('list_page'))
