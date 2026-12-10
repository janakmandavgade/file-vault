"""Catalog operations shared by the views and the maintenance worker."""
import os
import shutil

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import F, Sum

from . import dlcache
from .exceptions import Conflict, InsufficientStorage
from .models import File, Folder
from .utils import numbered_name


def ensure_root_folder(user):
    root = Folder.objects.filter(owner=user, parent__isnull=True).first()
    if root:
        return root
    try:
        with transaction.atomic():
            return Folder.objects.create(owner=user, parent=None, name='')
    except IntegrityError:
        return Folder.objects.get(owner=user, parent__isnull=True)


def name_taken(owner, folder, name, exclude_file=None, exclude_folder=None):
    files = File.objects.filter(owner=owner, folder=folder, name=name)
    if exclude_file is not None:
        files = files.exclude(pk=exclude_file.pk)
    folders = Folder.objects.filter(owner=owner, parent=folder, name=name)
    if exclude_folder is not None:
        folders = folders.exclude(pk=exclude_folder.pk)
    return files.exists() or folders.exists()


def free_name(owner, folder, name):
    """`name`, or the first free 'name (n).ext' in the folder."""
    candidate, n = name, 1
    while name_taken(owner, folder, candidate):
        n += 1
        candidate = numbered_name(name, n)
    return candidate


def check_disk_capacity(incoming_bytes):
    root = settings.VAULT_DATA_ROOT
    os.makedirs(root, exist_ok=True)
    usage = shutil.disk_usage(root)
    limit = usage.total * settings.STORAGE_MAX_USAGE_PERCENT / 100
    if usage.used + incoming_bytes > limit:
        raise InsufficientStorage()


def charge_quota(user, size):
    """Atomically add `size` bytes to the user's usage, or return False."""
    User = get_user_model()
    updated = User.objects.filter(pk=user.pk, used_bytes__lte=F('quota_bytes') - size).update(
        used_bytes=F('used_bytes') + size)
    return bool(updated)


def release_quota(user_id, size):
    if size:
        get_user_model().objects.filter(pk=user_id).update(used_bytes=F('used_bytes') - size)


def delete_file(file):
    with transaction.atomic():
        deleted, _ = File.objects.filter(pk=file.pk, owner_id=file.owner_id).delete()
        if deleted:
            release_quota(file.owner_id, file.size)
    if deleted:
        dlcache.forget(file.owner_id, file.pk)
    return bool(deleted)


def descendant_folder_ids(folder):
    ids, frontier = [folder.pk], [folder.pk]
    while frontier:
        frontier = list(Folder.objects.filter(owner_id=folder.owner_id, parent_id__in=frontier)
                        .values_list('pk', flat=True))
        ids.extend(frontier)
    return ids


def delete_folder(folder):
    if folder.is_root:
        raise Conflict('The root folder cannot be deleted.')
    with transaction.atomic():
        ids = descendant_folder_ids(folder)
        files = File.objects.filter(owner_id=folder.owner_id, folder_id__in=ids)
        file_ids = list(files.values_list('pk', flat=True))
        size = files.aggregate(total=Sum('size'))['total'] or 0
        files.delete()
        Folder.objects.filter(pk=folder.pk).delete()
        release_quota(folder.owner_id, size)
    for file_id in file_ids:
        dlcache.forget(folder.owner_id, file_id)


def would_create_cycle(folder, new_parent):
    node = new_parent
    while node is not None:
        if node.pk == folder.pk:
            return True
        node = node.parent
    return False
