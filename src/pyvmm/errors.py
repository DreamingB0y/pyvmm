"""Exception hierarchy exposed by pyvmm."""


class PyVmmError(Exception):
    """Base class for errors safe to present to a command-line user."""


class ConfigurationError(PyVmmError):
    pass


class KvmError(PyVmmError):
    pass


class KvmCapabilityError(KvmError):
    pass


class KvmIoctlError(KvmError):
    """An ioctl failed while operating on a named KVM object."""

    def __init__(self, operation: str, owner: str, cause: OSError) -> None:
        self.operation = operation
        self.owner = owner
        self.errno = cause.errno
        super().__init__(f"{operation} failed on {owner}: [errno {cause.errno}] {cause.strerror}")


class ImageFormatError(PyVmmError):
    pass


class GuestMemoryError(PyVmmError):
    pass


class DeviceError(PyVmmError):
    pass


class VmExitError(PyVmmError):
    pass
