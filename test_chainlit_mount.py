try:
    from chainlit.utils import mount_chainlit
    print("mount_chainlit exists")
except ImportError as e:
    print(f"ImportError: {e}")
