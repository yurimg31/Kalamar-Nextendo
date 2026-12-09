"""Compile the runtime debug-messenger helper against a scripted Vulkan implementation."""
import os
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
source = (root / "runtime/vk_device.c").read_text()
helper = source[source.index("static int create_debug_messenger("):source.index("\nstatic int create_instance(")]
harness = r"""
#include <assert.h>
#include <stdint.h>
#include <stddef.h>
#include <string.h>
typedef int VkResult;
typedef void *VkInstance;
typedef void *VkDebugUtilsMessengerEXT;
typedef void (*PFN_vkVoidFunction)(void);
typedef struct {
    int sType;
    unsigned messageSeverity, messageType;
    PFN_vkVoidFunction pfnUserCallback;
} VkDebugUtilsMessengerCreateInfoEXT;
typedef VkResult (*PFN_vkCreateDebugUtilsMessengerEXT)(VkInstance,
    const VkDebugUtilsMessengerCreateInfoEXT *, const void *, VkDebugUtilsMessengerEXT *);
typedef void (*PFN_vkDestroyDebugUtilsMessengerEXT)(VkInstance, VkDebugUtilsMessengerEXT, const void *);
#define VK_SUCCESS 0
#define VK_NULL_HANDLE NULL
#define VK_STRUCTURE_TYPE_DEBUG_UTILS_MESSENGER_CREATE_INFO_EXT 1
#define VK_DEBUG_UTILS_MESSAGE_SEVERITY_INFO_BIT_EXT 16
#define VK_DEBUG_UTILS_MESSAGE_SEVERITY_WARNING_BIT_EXT 256
#define VK_DEBUG_UTILS_MESSAGE_SEVERITY_ERROR_BIT_EXT 4096
#define VK_DEBUG_UTILS_MESSAGE_TYPE_GENERAL_BIT_EXT 1
#define VK_DEBUG_UTILS_MESSAGE_TYPE_VALIDATION_BIT_EXT 2
#define VK_DEBUG_UTILS_MESSAGE_TYPE_PERFORMANCE_BIT_EXT 4
#define VK_DEBUG_UTILS_MESSAGE_TYPE_DEVICE_ADDRESS_BINDING_BIT_EXT 8
static struct { VkInstance instance; int validation; VkDebugUtilsMessengerEXT messenger; } g_vk;
static int creates, destroys, binding_enabled, fail_create, missing_create, missing_destroy;
static unsigned last_type, last_severity;
static void debug_cb(void) {}
static VkResult mock_create(VkInstance instance, const VkDebugUtilsMessengerCreateInfoEXT *mi,
                            const void *allocator, VkDebugUtilsMessengerEXT *out) {
    (void)instance; (void)allocator;
    creates++;
    assert(mi->sType == VK_STRUCTURE_TYPE_DEBUG_UTILS_MESSENGER_CREATE_INFO_EXT);
    assert(mi->pfnUserCallback == debug_cb);
    last_type = mi->messageType;
    last_severity = mi->messageSeverity;
    assert(!(last_type & 8) || binding_enabled);
    if (fail_create) return -1;
    *out = (void *)(uintptr_t)(creates + 10);
    return VK_SUCCESS;
}
static void mock_destroy(VkInstance instance, VkDebugUtilsMessengerEXT messenger, const void *allocator) {
    (void)instance; (void)allocator;
    assert(messenger == g_vk.messenger);
    destroys++;
}
static PFN_vkVoidFunction vkGetInstanceProcAddr(VkInstance instance, const char *name) {
    (void)instance;
    if (!strcmp(name, "vkCreateDebugUtilsMessengerEXT"))
        return missing_create ? NULL : (PFN_vkVoidFunction)mock_create;
    assert(!strcmp(name, "vkDestroyDebugUtilsMessengerEXT"));
    return missing_destroy ? NULL : (PFN_vkVoidFunction)mock_destroy;
}
"""
checks = r"""
int main(void) {
    // Validation is available before the optional device extension is enabled.
    g_vk.validation = 1;
    assert(create_debug_messenger(0));
    assert(creates == 1 && destroys == 0 && last_type == 7 && !(last_severity & 16));
    VkDebugUtilsMessengerEXT original = g_vk.messenger;
    // Once the feature is enabled, replace the listener and retain validation.
    binding_enabled = 1;
    assert(create_debug_messenger(1));
    assert(creates == 2 && destroys == 1 && last_type == 15 && (last_severity & 16));
    assert(g_vk.messenger != original);
    original = g_vk.messenger;
    // A failed replacement keeps the active validation listener.
    fail_create = 1;
    assert(!create_debug_messenger(1));
    assert(g_vk.messenger == original && destroys == 1);
    fail_create = 0;
    missing_create = 1;
    assert(!create_debug_messenger(1));
    assert(creates == 3 && g_vk.messenger == original);
    missing_create = 0;
    missing_destroy = 1;
    assert(!create_debug_messenger(1));
    assert(creates == 3 && g_vk.messenger == original);
    missing_destroy = 0;
    // Address reporting can be used without requesting validation messages.
    g_vk.validation = 0;
    g_vk.messenger = NULL;
    assert(create_debug_messenger(1));
    assert(last_type == 8 && creates == 4 && destroys == 1);
    // No diagnostics requested: never create an empty message mask.
    g_vk.messenger = NULL;
    assert(create_debug_messenger(0));
    assert(creates == 4 && !g_vk.messenger);
}
"""
with tempfile.TemporaryDirectory() as folder:
    src = Path(folder) / "messenger.c"
    exe = Path(folder) / ("messenger.exe" if os.name == "nt" else "messenger")
    src.write_text(harness + helper + checks)
    subprocess.run([os.environ.get("CC", "clang"), "-std=c11", "-Wall", "-Wextra", "-Werror",
                    str(src), "-o", str(exe)], check=True)
    subprocess.run([str(exe)], check=True)
print("Vulkan debug messenger: 7 scenarios passed")
