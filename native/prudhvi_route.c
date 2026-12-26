#define COBJMACROS
#define INITGUID
#include <windows.h>
#include <mmdeviceapi.h>
#include <propsys.h>
#include <functiondiscoverykeys_devpkey.h>
#include <wchar.h>
#include <wctype.h>

#ifdef _WIN32
#define PAF_API __declspec(dllexport)
#else
#define PAF_API
#endif

/* Standard Windows Vista/7/8/10/11 Core Audio PolicyConfig COM identifiers */
DEFINE_GUID(CLSID_PolicyConfigClient_PAF,
    0x870af99c, 0x171d, 0x4f9e, 0xaf, 0x0d, 0xe6, 0x3d, 0xf4, 0x0c, 0x2b, 0xc9);
DEFINE_GUID(IID_IPolicyConfig_PAF,
    0xf8679f50, 0x850a, 0x41cf, 0x9c, 0x72, 0x43, 0x0f, 0x29, 0x02, 0x90, 0xc8);

typedef struct IPolicyConfig_PAF IPolicyConfig_PAF;

typedef struct IPolicyConfig_PAF_Vtbl {
    HRESULT (STDMETHODCALLTYPE *QueryInterface)(IPolicyConfig_PAF *This, REFIID riid, void **ppvObject);
    ULONG   (STDMETHODCALLTYPE *AddRef)(IPolicyConfig_PAF *This);
    ULONG   (STDMETHODCALLTYPE *Release)(IPolicyConfig_PAF *This);
    HRESULT (STDMETHODCALLTYPE *GetMixFormat)(IPolicyConfig_PAF *This, LPCWSTR, void **);
    HRESULT (STDMETHODCALLTYPE *GetDeviceFormat)(IPolicyConfig_PAF *This, LPCWSTR, INT, void **);
    HRESULT (STDMETHODCALLTYPE *ResetDeviceFormat)(IPolicyConfig_PAF *This, LPCWSTR);
    HRESULT (STDMETHODCALLTYPE *SetDeviceFormat)(IPolicyConfig_PAF *This, LPCWSTR, void *, void *);
    HRESULT (STDMETHODCALLTYPE *GetProcessingPeriod)(IPolicyConfig_PAF *This, LPCWSTR, INT, void *, void *);
    HRESULT (STDMETHODCALLTYPE *SetProcessingPeriod)(IPolicyConfig_PAF *This, LPCWSTR, void *);
    HRESULT (STDMETHODCALLTYPE *GetShareMode)(IPolicyConfig_PAF *This, LPCWSTR, void *);
    HRESULT (STDMETHODCALLTYPE *SetShareMode)(IPolicyConfig_PAF *This, LPCWSTR, void *);
    HRESULT (STDMETHODCALLTYPE *GetPropertyValue)(IPolicyConfig_PAF *This, LPCWSTR, const PROPERTYKEY *, PROPVARIANT *);
    HRESULT (STDMETHODCALLTYPE *SetPropertyValue)(IPolicyConfig_PAF *This, LPCWSTR, const PROPERTYKEY *, PROPVARIANT *);
    HRESULT (STDMETHODCALLTYPE *SetDefaultEndpoint)(IPolicyConfig_PAF *This, LPCWSTR wszDeviceId, ERole role);
    HRESULT (STDMETHODCALLTYPE *SetEndpointVisibility)(IPolicyConfig_PAF *This, LPCWSTR, INT);
} IPolicyConfig_PAF_Vtbl;

struct IPolicyConfig_PAF {
    const IPolicyConfig_PAF_Vtbl *lpVtbl;
};

static int com_begin(int *did_init) {
    HRESULT hr = CoInitializeEx(NULL, COINIT_MULTITHREADED);
    if (hr == S_OK || hr == S_FALSE) {
        *did_init = 1;
        return 0;
    }
    if (hr == RPC_E_CHANGED_MODE) {
        /* Calling thread already initialized COM (e.g. Qt STA main thread). */
        *did_init = 0;
        return 0;
    }
    *did_init = 0;
    return -1;
}

static void com_end(int did_init) {
    if (did_init) {
        CoUninitialize();
    }
}

static int copy_wstr(wchar_t *dst, int dst_len, const wchar_t *src) {
    if (!dst || dst_len <= 0 || !src) return -1;
    size_t n = wcslen(src);
    if (n >= (size_t)dst_len) return -2;
    wmemcpy(dst, src, n);
    dst[n] = L'\0';
    return 0;
}

static void norm_lower_trim(const wchar_t *src, wchar_t *dst, int dst_len) {
    int j = 0;
    if (!src || !dst || dst_len <= 0) return;
    while (*src && iswspace((wint_t)*src)) src++;
    while (*src && j < dst_len - 1) {
        dst[j++] = (wchar_t)towlower((wint_t)*src++);
    }
    while (j > 0 && iswspace((wint_t)dst[j - 1])) j--;
    dst[j] = L'\0';
    /* Strip trailing " [loopback]" suffix if present */
    const wchar_t *suffix = L"[loopback]";
    const int slen = 10;
    if (j >= slen && wcscmp(dst + j - slen, suffix) == 0) {
        j -= slen;
        while (j > 0 && iswspace((wint_t)dst[j - 1])) j--;
        dst[j] = L'\0';
    }
}

PAF_API int paf_get_default_render_id(wchar_t *out_buf, int buf_len) {
    if (!out_buf || buf_len <= 0) return -1;
    out_buf[0] = L'\0';
    int did_init = 0;
    if (com_begin(&did_init) != 0) return -2;

    int rc = -3;
    IMMDeviceEnumerator *en = NULL;
    HRESULT hr = CoCreateInstance(&CLSID_MMDeviceEnumerator, NULL, CLSCTX_ALL,
                                  &IID_IMMDeviceEnumerator, (void **)&en);
    if (SUCCEEDED(hr) && en) {
        IMMDevice *dev = NULL;
        hr = IMMDeviceEnumerator_GetDefaultAudioEndpoint(en, eRender, eConsole, &dev);
        if (SUCCEEDED(hr) && dev) {
            LPWSTR id = NULL;
            hr = IMMDevice_GetId(dev, &id);
            if (SUCCEEDED(hr) && id) {
                rc = copy_wstr(out_buf, buf_len, id);
                CoTaskMemFree(id);
            }
            IMMDevice_Release(dev);
        }
        IMMDeviceEnumerator_Release(en);
    }
    com_end(did_init);
    return rc;
}

PAF_API int paf_get_render_name_by_id(const wchar_t *device_id, wchar_t *out_buf, int buf_len) {
    if (!device_id || !device_id[0] || !out_buf || buf_len <= 0) return -1;
    out_buf[0] = L'\0';
    int did_init = 0;
    if (com_begin(&did_init) != 0) return -2;

    int rc = -3;
    IMMDeviceEnumerator *en = NULL;
    HRESULT hr = CoCreateInstance(&CLSID_MMDeviceEnumerator, NULL, CLSCTX_ALL,
                                  &IID_IMMDeviceEnumerator, (void **)&en);
    if (SUCCEEDED(hr) && en) {
        IMMDevice *dev = NULL;
        hr = IMMDeviceEnumerator_GetDevice(en, device_id, &dev);
        if (SUCCEEDED(hr) && dev) {
            IPropertyStore *ps = NULL;
            if (SUCCEEDED(IMMDevice_OpenPropertyStore(dev, STGM_READ, &ps)) && ps) {
                PROPVARIANT var;
                PropVariantInit(&var);
                if (SUCCEEDED(IPropertyStore_GetValue(ps, &PKEY_Device_FriendlyName, &var)) && var.vt == VT_LPWSTR && var.pwszVal) {
                    rc = copy_wstr(out_buf, buf_len, var.pwszVal);
                }
                PropVariantClear(&var);
                IPropertyStore_Release(ps);
            }
            IMMDevice_Release(dev);
        }
        IMMDeviceEnumerator_Release(en);
    }
    com_end(did_init);
    return rc;
}

PAF_API int paf_find_render_id_by_name(const wchar_t *target_name, wchar_t *out_buf, int buf_len) {
    if (!target_name || !target_name[0] || !out_buf || buf_len <= 0) return -1;
    out_buf[0] = L'\0';
    wchar_t want[512];
    norm_lower_trim(target_name, want, 512);
    if (!want[0]) return -1;

    int did_init = 0;
    if (com_begin(&did_init) != 0) return -2;

    int rc = -3;
    wchar_t fallback_id[512];
    fallback_id[0] = L'\0';

    IMMDeviceEnumerator *en = NULL;
    HRESULT hr = CoCreateInstance(&CLSID_MMDeviceEnumerator, NULL, CLSCTX_ALL,
                                  &IID_IMMDeviceEnumerator, (void **)&en);
    if (SUCCEEDED(hr) && en) {
        IMMDeviceCollection *col = NULL;
        if (SUCCEEDED(IMMDeviceEnumerator_EnumAudioEndpoints(en, eRender, DEVICE_STATE_ACTIVE, &col)) && col) {
            UINT count = 0;
            IMMDeviceCollection_GetCount(col, &count);
            for (UINT i = 0; i < count; i++) {
                IMMDevice *d = NULL;
                if (SUCCEEDED(IMMDeviceCollection_Item(col, i, &d)) && d) {
                    LPWSTR id = NULL;
                    IPropertyStore *ps = NULL;
                    if (SUCCEEDED(IMMDevice_GetId(d, &id)) && id) {
                        if (SUCCEEDED(IMMDevice_OpenPropertyStore(d, STGM_READ, &ps)) && ps) {
                            PROPVARIANT var;
                            PropVariantInit(&var);
                            if (SUCCEEDED(IPropertyStore_GetValue(ps, &PKEY_Device_FriendlyName, &var)) && var.vt == VT_LPWSTR && var.pwszVal) {
                                wchar_t cur[512];
                                norm_lower_trim(var.pwszVal, cur, 512);
                                if (wcscmp(cur, want) == 0) {
                                    rc = copy_wstr(out_buf, buf_len, id);
                                    PropVariantClear(&var);
                                    IPropertyStore_Release(ps);
                                    CoTaskMemFree(id);
                                    IMMDevice_Release(d);
                                    break;
                                } else if (!fallback_id[0] && (wcsstr(cur, want) != NULL || wcsstr(want, cur) != NULL)) {
                                    copy_wstr(fallback_id, 512, id);
                                }
                            }
                            PropVariantClear(&var);
                            IPropertyStore_Release(ps);
                        }
                        CoTaskMemFree(id);
                    }
                    IMMDevice_Release(d);
                }
            }
            IMMDeviceCollection_Release(col);
        }
        IMMDeviceEnumerator_Release(en);
    }

    if (rc != 0 && fallback_id[0]) {
        rc = copy_wstr(out_buf, buf_len, fallback_id);
    }
    com_end(did_init);
    return rc;
}

PAF_API int paf_set_default_render_id(const wchar_t *device_id) {
    if (!device_id || !device_id[0]) return -1;
    int did_init = 0;
    if (com_begin(&did_init) != 0) return -2;

    int rc = -3;
    IPolicyConfig_PAF *pc = NULL;
    HRESULT hr = CoCreateInstance(&CLSID_PolicyConfigClient_PAF, NULL, CLSCTX_ALL,
                                  &IID_IPolicyConfig_PAF, (void **)&pc);
    if (SUCCEEDED(hr) && pc) {
        HRESULT h1 = pc->lpVtbl->SetDefaultEndpoint(pc, device_id, eConsole);
        HRESULT h2 = pc->lpVtbl->SetDefaultEndpoint(pc, device_id, eMultimedia);
        pc->lpVtbl->Release(pc);
        if (SUCCEEDED(h1) && SUCCEEDED(h2)) {
            rc = 0;
        } else if (SUCCEEDED(h1) || SUCCEEDED(h2)) {
            rc = 0;
        } else {
            rc = -4;
        }
    }
    com_end(did_init);
    return rc;
}
