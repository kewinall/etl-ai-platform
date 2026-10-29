"""AISERVER Linux/x86_64 parser restrictions; unsupported hosts fail closed.

Landlock ABI>=3 restricts file access; seccomp denies new sockets/processes.
These layers supplement the non-root read-only container and resource limits.
"""
import ctypes as c
import os
import platform
import resource
from pathlib import Path


class Ruleset(c.Structure):
    _fields_=[('handled_access_fs',c.c_uint64)]


class PathRule(c.Structure):
    _pack_=1
    _fields_=[('allowed_access',c.c_uint64),('parent_fd',c.c_int32)]


class Filter(c.Structure):
    _fields_=[('code',c.c_ushort),('jt',c.c_ubyte),('jf',c.c_ubyte),('k',c.c_uint32)]


class Program(c.Structure):
    _fields_=[('length',c.c_ushort),('filter',c.POINTER(Filter))]


def restrict(original,scratch):
    if platform.system()!='Linux' or platform.machine()!='x86_64':
        raise RuntimeError('parser isolation requires validated Linux x86_64')
    libc=c.CDLL(None,use_errno=True)
    libc.syscall.restype=c.c_long
    if libc.prctl(38,1,0,0,0)!=0:
        raise RuntimeError('no_new_privs unavailable')
    abi=libc.syscall(444,c.c_void_p(),c.c_size_t(0),1)
    if abi<3:
        raise RuntimeError('Landlock ABI3 required')
    rules=Ruleset((1<<15)-1)
    rules_fd=libc.syscall(444,c.byref(rules),c.sizeof(rules),0)
    if rules_fd<0:
        raise RuntimeError('Landlock ruleset unavailable')
    try:
        read=(1<<2)|(1<<3)
        write=read|sum(1<<i for i in (1,4,5,7,8,13,14))
        paths=[(Path(original).resolve(),1<<2),(Path(scratch).resolve(),write),
               (Path(__file__).resolve().parent,read),(Path('/usr/local/lib'),read),
               (Path('/usr/share/zoneinfo'),read)]
        for path,rights in paths:
            if not path.exists():
                continue
            fd=os.open(path,os.O_PATH|os.O_CLOEXEC)
            try:
                rule=PathRule(rights,fd)
                if libc.syscall(445,rules_fd,1,c.byref(rule),0)!=0:
                    raise RuntimeError('Landlock path restriction failed')
            finally:
                os.close(fd)
        if libc.syscall(446,rules_fd,0)!=0:
            raise RuntimeError('Landlock enforcement failed')
    finally:
        os.close(rules_fd)
    # Native x86_64 only; reject x32/compat ABI before checking syscall numbers.
    instructions=[(0x20,0,0,4),(0x15,1,0,0xc000003e),(0x06,0,0,0x80000000),
                  (0x20,0,0,0),(0x35,0,1,0x40000000),(0x06,0,0,0x50001)]
    for number in (41,42,53,56,57,58,59,62,101,200,234,310,311,312,321,322,425,426,427,434,435,438,440):
        instructions.extend([(0x15,0,1,number),(0x06,0,0,0x50001)])
    instructions.append((0x06,0,0,0x7fff0000))
    filters=(Filter*len(instructions))(*(Filter(*entry) for entry in instructions))
    program=Program(len(filters),filters)
    if libc.prctl(22,2,c.byref(program),0,0)!=0:
        raise RuntimeError('seccomp enforcement failed')
    resource.setrlimit(resource.RLIMIT_AS,(1792*1024**2,1792*1024**2))
    resource.setrlimit(resource.RLIMIT_CPU,(900,901))
    resource.setrlimit(resource.RLIMIT_FSIZE,(8*1024**3,8*1024**3))
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    resource.setrlimit(resource.RLIMIT_NOFILE,(64,64))
    return {'landlock_abi':abi,'network':'denied','exec':'denied','address_space_mib':1792}
