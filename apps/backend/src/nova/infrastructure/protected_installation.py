"""Bounded ACL/identity admission for fixed machine installation trees."""
from contextlib import contextmanager, ExitStack
import os
import time
from nova.domain.tasks import TaskError
from nova.infrastructure.application_permission_store import check_acl


def unsafe():
    return TaskError('APP_INSTALLATION_UNSAFE','Kurulum ağacı korumalı olarak doğrulanamadı; izin/başlatma reddedildi.',403)


@contextmanager
def protected_installation(native, image, definition, *, clock=time.monotonic,
                           acl=check_acl, entries_limit=8192, directory_limit=512, seconds=6):
    root=native.known_folder(definition.root)
    try: image.relative_to(root)
    except ValueError:raise unsafe() from None
    started=clock();count=0;directories=0
    try:
        with ExitStack() as stack:
            # Leases retain ancestors and all visited directories through launch.
            parts=image.parent.relative_to(root).parts
            ancestors=[root]
            for part in parts:ancestors.append(ancestors[-1]/part)
            for path in ancestors:
                info=stack.enter_context(native.guarded(path))
                if not info.attributes & 0x10:raise unsafe()
                acl(info.handle,protected_install=True)
            pending=[image.parent]
            while pending:
                directory=pending.pop();directories+=1
                if directories>directory_limit or clock()-started>seconds:raise unsafe()
                with os.scandir(directory) as source:
                    for entry in source:
                        count+=1
                        if count>entries_limit or clock()-started>seconds:raise unsafe()
                        path=directory/entry.name
                        # Never follow reparse entries; native guard validates final path.
                        with ExitStack() as item:
                            info=item.enter_context(getattr(native,'guarded_child',native.guarded)(path))
                            if definition.installation_policy=='machine_edge_b' and path==image.parent/'SetupMetrics':
                                if not info.attributes & 0x10:raise unsafe()
                                acl(info.handle,protected_install=True,metrics_data=True)
                                stack.enter_context(item.pop_all())
                                # Declared data-only role, not an ignored subtree.
                                with os.scandir(path) as metrics:
                                    for record in metrics:
                                        count+=1
                                        if count>entries_limit or clock()-started>seconds:raise unsafe()
                                        data=path/record.name
                                        with getattr(native,'guarded_child',native.guarded)(data) as data_info:
                                            if data_info.attributes & 0x10 or data.suffix.lower() not in ('.pma','.tmp'):raise unsafe()
                                            acl(data_info.handle,protected_install=True,metrics_data=True)
                                            with data.open('rb') as source:
                                                if source.read(2)==b'MZ':raise unsafe()
                                continue
                            acl(info.handle,protected_install=True)
                            if info.attributes & 0x10:
                                # Keep this lease after walking its children too.
                                stack.enter_context(item.pop_all())
                                pending.append(path)
            yield
    except (OSError,TaskError) as error:
        # Do not relabel a downstream signer/revocation/launch failure as ACL.
        if isinstance(error,TaskError) and error.code not in ('APP_STORE_UNAVAILABLE','PATH_UNAVAILABLE'):raise
        raise unsafe() from None


@contextmanager
def user_installation(native,image,definition,*,acl=check_acl):
    # Writable current-user installation is explicit Policy C, not a protected tree.
    root=native.known_folder('local_app_data')
    expected=root/'Programs/Microsoft VS Code/Code.exe'
    if image!=expected or definition.installation_policy!='user_vscode_c':raise unsafe()
    try:
        with ExitStack() as stack:
            for path in (root,root/'Programs',image.parent,image):
                info=stack.enter_context(native.guarded(path))
                acl(info.handle)  # only current user/SYSTEM/Admins may own/write
            yield
    except (OSError,TaskError) as error:
        if isinstance(error,TaskError) and error.code not in ('APP_STORE_UNAVAILABLE','PATH_UNAVAILABLE'):raise
        raise unsafe() from None
