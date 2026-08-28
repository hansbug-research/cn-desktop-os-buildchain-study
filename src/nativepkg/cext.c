/* 形态一：手写的 raw CPython C API 扩展。 */
#define PY_SSIZE_T_CLEAN
#include <Python.h>

static PyObject *cext_fnv1a(PyObject *self, PyObject *args) {
    const char *s;
    Py_ssize_t n;
    if (!PyArg_ParseTuple(args, "s#", &s, &n)) return NULL;
    unsigned long long h = 1469598103934665603ULL;
    for (Py_ssize_t i = 0; i < n; i++) {
        h ^= (unsigned char)s[i];
        h *= 1099511628211ULL;
    }
    return PyLong_FromUnsignedLongLong(h);
}

static PyMethodDef M[] = {
    {"fnv1a", cext_fnv1a, METH_VARARGS, "FNV-1a 64"},
    {NULL, NULL, 0, NULL}
};
static struct PyModuleDef mod = {PyModuleDef_HEAD_INIT, "nativepkg.cext", NULL, -1, M};
PyMODINIT_FUNC PyInit_cext(void) { return PyModule_Create(&mod); }
