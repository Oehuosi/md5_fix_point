// Vulkan compute shim for md5fp.
//
// 对 Python 侧暴露一个很小的 C ABI：
//   md5fp_vulkan_available()
//   md5fp_vulkan_device_name()
//   md5fp_vulkan_run(start_hi, start_lo, seed, mode, count, &max_score)
//   md5fp_vulkan_read_scores(out, count)
//   md5fp_vulkan_last_error()
//
// 所有 Vulkan 资源在首次调用时创建并复用；分数缓冲与 group-max 缓冲按需扩容。
// 设备内存使用 HOST_VISIBLE | HOST_COHERENT，主机在 fence 之后直接读取。

#include <vulkan/vulkan.h>

#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "md5fp_vulkan_spv.h"

#ifndef LOCAL_SIZE
#define LOCAL_SIZE 256u
#endif
#ifndef MD5FP_VULKAN_UNROLL
#define MD5FP_VULKAN_UNROLL 8u
#endif
#define MAX_ERROR 512
#define MAX_SLOTS 8

typedef struct {
    int initialized;
    int failed;
    char error[MAX_ERROR];

    VkInstance instance;
    VkPhysicalDevice physical;
    VkPhysicalDeviceProperties props;
    VkDevice device;
    VkQueue queue;
    uint32_t queue_family;

    VkCommandPool command_pool;
    VkCommandBuffer command_buffer;
    VkFence fence;

    VkDescriptorSetLayout set_layout;
    VkPipelineLayout pipeline_layout;
    VkPipeline pipeline;
    VkDescriptorPool descriptor_pool;
    VkDescriptorSet descriptor_set[MAX_SLOTS];

    VkBuffer scores_buffer[MAX_SLOTS];
    VkDeviceMemory scores_memory[MAX_SLOTS];
    void *scores_map[MAX_SLOTS];
    VkDeviceSize scores_capacity[MAX_SLOTS];

    VkBuffer group_buffer[MAX_SLOTS];
    VkDeviceMemory group_memory[MAX_SLOTS];
    void *group_map[MAX_SLOTS];
    VkDeviceSize group_capacity[MAX_SLOTS];

    uint64_t cached_count[MAX_SLOTS];
} context_t;

static context_t g_ctx;
static pthread_mutex_t g_lock = PTHREAD_MUTEX_INITIALIZER;

static void set_error(const char *message) {
    snprintf(g_ctx.error, sizeof(g_ctx.error), "%s", message ? message : "");
}

#define VK_TRY(expr)                                                       \
    do {                                                                   \
        VkResult result_ = (expr);                                         \
        if (result_ != VK_SUCCESS) {                                       \
            snprintf(g_ctx.error, sizeof(g_ctx.error), "%s:%d VkResult=%d", \
                     __FILE__, __LINE__, (int)result_);                    \
            return -1;                                                     \
        }                                                                  \
    } while (0)

#define VK_TRY_UNLOCK(expr)                                                \
    do {                                                                   \
        VkResult result_ = (expr);                                         \
        if (result_ != VK_SUCCESS) {                                       \
            snprintf(g_ctx.error, sizeof(g_ctx.error), "%s:%d VkResult=%d", \
                     __FILE__, __LINE__, (int)result_);                    \
            pthread_mutex_unlock(&g_lock);                                 \
            return -1;                                                     \
        }                                                                  \
    } while (0)

static uint32_t find_memory_type(uint32_t type_bits, VkMemoryPropertyFlags flags) {
    VkPhysicalDeviceMemoryProperties memory;
    vkGetPhysicalDeviceMemoryProperties(g_ctx.physical, &memory);
    for (uint32_t i = 0; i < memory.memoryTypeCount; ++i) {
        if ((type_bits & (1u << i)) &&
            (memory.memoryTypes[i].propertyFlags & flags) == flags) {
            return i;
        }
    }
    return UINT32_MAX;
}

static int ensure_buffer(VkBuffer *buffer, VkDeviceMemory *memory, void **map,
                         VkDeviceSize *capacity, VkDeviceSize needed,
                         int *changed) {
    if (*buffer != VK_NULL_HANDLE && *capacity >= needed) {
        return 0;
    }
    *changed = 1;
    if (*buffer != VK_NULL_HANDLE) {
        vkDestroyBuffer(g_ctx.device, *buffer, NULL);
        vkFreeMemory(g_ctx.device, *memory, NULL);
        *buffer = VK_NULL_HANDLE;
        *memory = VK_NULL_HANDLE;
        *map = NULL;
        *capacity = 0;
    }
    if (needed == 0) {
        needed = 1;
    }

    VkBufferCreateInfo info;
    memset(&info, 0, sizeof(info));
    info.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO;
    info.size = needed;
    info.usage = VK_BUFFER_USAGE_STORAGE_BUFFER_BIT;
    info.sharingMode = VK_SHARING_MODE_EXCLUSIVE;
    VK_TRY(vkCreateBuffer(g_ctx.device, &info, NULL, buffer));

    VkMemoryRequirements requirements;
    vkGetBufferMemoryRequirements(g_ctx.device, *buffer, &requirements);
    uint32_t type_index = find_memory_type(
        requirements.memoryTypeBits,
        VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT);
    if (type_index == UINT32_MAX) {
        set_error("no host-visible coherent memory type");
        return -1;
    }

    VkMemoryAllocateInfo allocate;
    memset(&allocate, 0, sizeof(allocate));
    allocate.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO;
    allocate.allocationSize = requirements.size;
    allocate.memoryTypeIndex = type_index;
    VK_TRY(vkAllocateMemory(g_ctx.device, &allocate, NULL, memory));
    VK_TRY(vkBindBufferMemory(g_ctx.device, *buffer, *memory, 0));
    VK_TRY(vkMapMemory(g_ctx.device, *memory, 0, VK_WHOLE_SIZE, 0, map));
    *capacity = needed;
    return 0;
}

static int update_descriptors(void) {
    for (int slot = 0; slot < MAX_SLOTS; ++slot) {
        VkDescriptorBufferInfo scores_info;
        scores_info.buffer = g_ctx.scores_buffer[slot];
        scores_info.offset = 0;
        scores_info.range = VK_WHOLE_SIZE;

        VkDescriptorBufferInfo group_info;
        group_info.buffer = g_ctx.group_buffer[slot];
        group_info.offset = 0;
        group_info.range = VK_WHOLE_SIZE;

        VkWriteDescriptorSet writes[2];
        memset(writes, 0, sizeof(writes));
        writes[0].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
        writes[0].dstSet = g_ctx.descriptor_set[slot];
        writes[0].dstBinding = 0;
        writes[0].descriptorCount = 1;
        writes[0].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
        writes[0].pBufferInfo = &scores_info;
        writes[1] = writes[0];
        writes[1].dstBinding = 1;
        writes[1].pBufferInfo = &group_info;
        vkUpdateDescriptorSets(g_ctx.device, 2, writes, 0, NULL);
    }
    return 0;
}

static int select_physical_device(void) {
    uint32_t count = 0;
    VK_TRY(vkEnumeratePhysicalDevices(g_ctx.instance, &count, NULL));
    if (count == 0) {
        set_error("no Vulkan physical devices");
        return -1;
    }
    VkPhysicalDevice *devices = calloc(count, sizeof(*devices));
    if (!devices) {
        set_error("out of memory");
        return -1;
    }
    VkResult result = vkEnumeratePhysicalDevices(g_ctx.instance, &count, devices);
    if (result != VK_SUCCESS) {
        free(devices);
        set_error("vkEnumeratePhysicalDevices failed");
        return -1;
    }

    int wanted = 0;
    const char *env = getenv("MD5FP_VULKAN_DEVICE");
    if (env && *env) {
        wanted = atoi(env);
    }

    int gpu_index = 0;
    for (uint32_t i = 0; i < count; ++i) {
        VkPhysicalDeviceProperties props;
        vkGetPhysicalDeviceProperties(devices[i], &props);
        if (props.deviceType != VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU &&
            props.deviceType != VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU) {
            continue;
        }
        uint32_t families = 0;
        vkGetPhysicalDeviceQueueFamilyProperties(devices[i], &families, NULL);
        VkQueueFamilyProperties *queue_props = calloc(families, sizeof(*queue_props));
        if (!queue_props) {
            continue;
        }
        vkGetPhysicalDeviceQueueFamilyProperties(devices[i], &families, queue_props);
        int found = -1;
        for (uint32_t f = 0; f < families; ++f) {
            if (queue_props[f].queueFlags & VK_QUEUE_COMPUTE_BIT) {
                found = (int)f;
                break;
            }
        }
        free(queue_props);
        if (found < 0) {
            continue;
        }
        if (gpu_index == wanted) {
            g_ctx.physical = devices[i];
            g_ctx.props = props;
            g_ctx.queue_family = (uint32_t)found;
            free(devices);
            return 0;
        }
        gpu_index++;
    }

    free(devices);
    set_error("no Vulkan GPU with a compute queue");
    return -1;
}

static int create_instance(void) {
    VkApplicationInfo app;
    memset(&app, 0, sizeof(app));
    app.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO;
    app.pApplicationName = "md5fp";
    app.applicationVersion = 1;
    app.pEngineName = "md5fp";
    app.engineVersion = 1;
    app.apiVersion = VK_API_VERSION_1_2;

    VkInstanceCreateInfo info;
    memset(&info, 0, sizeof(info));
    info.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO;
    info.pApplicationInfo = &app;
    VK_TRY(vkCreateInstance(&info, NULL, &g_ctx.instance));
    return 0;
}

static int create_device_and_queue(void) {
    float priority = 1.0f;
    VkDeviceQueueCreateInfo queue_info;
    memset(&queue_info, 0, sizeof(queue_info));
    queue_info.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO;
    queue_info.queueFamilyIndex = g_ctx.queue_family;
    queue_info.queueCount = 1;
    queue_info.pQueuePriorities = &priority;

    VkDeviceCreateInfo info;
    memset(&info, 0, sizeof(info));
    info.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO;
    info.queueCreateInfoCount = 1;
    info.pQueueCreateInfos = &queue_info;
    VK_TRY(vkCreateDevice(g_ctx.physical, &info, NULL, &g_ctx.device));
    vkGetDeviceQueue(g_ctx.device, g_ctx.queue_family, 0, &g_ctx.queue);
    return 0;
}

static int create_commands(void) {
    VkCommandPoolCreateInfo pool_info;
    memset(&pool_info, 0, sizeof(pool_info));
    pool_info.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO;
    pool_info.flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
    pool_info.queueFamilyIndex = g_ctx.queue_family;
    VK_TRY(vkCreateCommandPool(g_ctx.device, &pool_info, NULL, &g_ctx.command_pool));

    VkCommandBufferAllocateInfo alloc_info;
    memset(&alloc_info, 0, sizeof(alloc_info));
    alloc_info.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO;
    alloc_info.commandPool = g_ctx.command_pool;
    alloc_info.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
    alloc_info.commandBufferCount = 1;
    VK_TRY(vkAllocateCommandBuffers(g_ctx.device, &alloc_info, &g_ctx.command_buffer));

    VkFenceCreateInfo fence_info;
    memset(&fence_info, 0, sizeof(fence_info));
    fence_info.sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO;
    VK_TRY(vkCreateFence(g_ctx.device, &fence_info, NULL, &g_ctx.fence));
    return 0;
}

static int create_pipeline(void) {
    VkDescriptorSetLayoutBinding bindings[2];
    memset(bindings, 0, sizeof(bindings));
    for (int i = 0; i < 2; ++i) {
        bindings[i].binding = (uint32_t)i;
        bindings[i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
        bindings[i].descriptorCount = 1;
        bindings[i].stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
    }

    VkDescriptorSetLayoutCreateInfo set_info;
    memset(&set_info, 0, sizeof(set_info));
    set_info.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO;
    set_info.bindingCount = 2;
    set_info.pBindings = bindings;
    VK_TRY(vkCreateDescriptorSetLayout(g_ctx.device, &set_info, NULL,
                                       &g_ctx.set_layout));

    VkPushConstantRange range;
    memset(&range, 0, sizeof(range));
    range.stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
    range.offset = 0;
    range.size = 32;

    VkPipelineLayoutCreateInfo layout_info;
    memset(&layout_info, 0, sizeof(layout_info));
    layout_info.sType = VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO;
    layout_info.setLayoutCount = 1;
    layout_info.pSetLayouts = &g_ctx.set_layout;
    layout_info.pushConstantRangeCount = 1;
    layout_info.pPushConstantRanges = &range;
    VK_TRY(vkCreatePipelineLayout(g_ctx.device, &layout_info, NULL,
                                  &g_ctx.pipeline_layout));

    VkShaderModuleCreateInfo module_info;
    memset(&module_info, 0, sizeof(module_info));
    module_info.sType = VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO;
    module_info.codeSize = md5fp_vulkan_spv_len;
    module_info.pCode = (const uint32_t *)md5fp_vulkan_spv;
    VkShaderModule module;
    VK_TRY(vkCreateShaderModule(g_ctx.device, &module_info, NULL, &module));

    VkComputePipelineCreateInfo pipeline_info;
    memset(&pipeline_info, 0, sizeof(pipeline_info));
    pipeline_info.sType = VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO;
    pipeline_info.stage.sType =
        VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
    pipeline_info.stage.stage = VK_SHADER_STAGE_COMPUTE_BIT;
    pipeline_info.stage.module = module;
    pipeline_info.stage.pName = "main";
    pipeline_info.layout = g_ctx.pipeline_layout;
    VkResult result = vkCreateComputePipelines(
        g_ctx.device, VK_NULL_HANDLE, 1, &pipeline_info, NULL, &g_ctx.pipeline);
    vkDestroyShaderModule(g_ctx.device, module, NULL);
    if (result != VK_SUCCESS) {
        set_error("vkCreateComputePipelines failed");
        return -1;
    }
    return 0;
}

static int create_descriptors(void) {
    VkDescriptorPoolSize size;
    memset(&size, 0, sizeof(size));
    size.type = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
    size.descriptorCount = 2 * MAX_SLOTS;

    VkDescriptorPoolCreateInfo pool_info;
    memset(&pool_info, 0, sizeof(pool_info));
    pool_info.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO;
    pool_info.maxSets = MAX_SLOTS;
    pool_info.poolSizeCount = 1;
    pool_info.pPoolSizes = &size;
    VK_TRY(vkCreateDescriptorPool(g_ctx.device, &pool_info, NULL,
                                  &g_ctx.descriptor_pool));

    VkDescriptorSetLayout layouts[MAX_SLOTS];
    for (int i = 0; i < MAX_SLOTS; ++i) {
        layouts[i] = g_ctx.set_layout;
    }

    VkDescriptorSetAllocateInfo alloc_info;
    memset(&alloc_info, 0, sizeof(alloc_info));
    alloc_info.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO;
    alloc_info.descriptorPool = g_ctx.descriptor_pool;
    alloc_info.descriptorSetCount = MAX_SLOTS;
    alloc_info.pSetLayouts = layouts;
    VK_TRY(vkAllocateDescriptorSets(g_ctx.device, &alloc_info,
                                    g_ctx.descriptor_set));
    return 0;
}

static int initialize_locked(void) {
    if (g_ctx.initialized) {
        return 0;
    }
    if (g_ctx.failed) {
        return -1;
    }

    if (create_instance() != 0) goto fail;
    if (select_physical_device() != 0) goto fail;
    if (create_device_and_queue() != 0) goto fail;
    if (create_commands() != 0) goto fail;
    if (create_pipeline() != 0) goto fail;
    if (create_descriptors() != 0) goto fail;

    g_ctx.initialized = 1;
    return 0;

fail:
    g_ctx.failed = 1;
    if (g_ctx.error[0] == '\0') {
        set_error("Vulkan initialization failed");
    }
    return -1;
}

static int ensure_resources_locked(uint64_t count, uint64_t groups) {
    int changed = 0;
    VkDeviceSize scores_size = (VkDeviceSize)count;
    VkDeviceSize group_size = (VkDeviceSize)groups * sizeof(uint32_t);
    for (int slot = 0; slot < MAX_SLOTS; ++slot) {
        if (ensure_buffer(&g_ctx.scores_buffer[slot],
                          &g_ctx.scores_memory[slot],
                          &g_ctx.scores_map[slot],
                          &g_ctx.scores_capacity[slot],
                          scores_size, &changed) != 0) {
            return -1;
        }
        if (ensure_buffer(&g_ctx.group_buffer[slot],
                          &g_ctx.group_memory[slot],
                          &g_ctx.group_map[slot],
                          &g_ctx.group_capacity[slot],
                          group_size, &changed) != 0) {
            return -1;
        }
    }
    if (changed) {
        return update_descriptors();
    }
    return 0;
}

int md5fp_vulkan_available(void) {
    int result;
    pthread_mutex_lock(&g_lock);
    result = initialize_locked() == 0 ? 1 : 0;
    pthread_mutex_unlock(&g_lock);
    return result;
}

const char *md5fp_vulkan_device_name(void) {
    int result;
    pthread_mutex_lock(&g_lock);
    result = initialize_locked();
    pthread_mutex_unlock(&g_lock);
    return result == 0 ? g_ctx.props.deviceName : "";
}

const char *md5fp_vulkan_last_error(void) {
    return g_ctx.error;
}

int md5fp_vulkan_run_many(uint64_t start_hi, uint64_t start_lo, uint64_t seed,
                          int mode, uint64_t count, int batches,
                          int *max_scores) {
    if (!max_scores) {
        return -1;
    }
    if (count > UINT32_MAX) {
        set_error("count exceeds shader uint range");
        return -1;
    }
    if (batches < 1 || batches > MAX_SLOTS) {
        set_error("batches outside 1..MAX_SLOTS");
        return -1;
    }

    pthread_mutex_lock(&g_lock);
    if (initialize_locked() != 0) {
        pthread_mutex_unlock(&g_lock);
        return -1;
    }
    if (count == 0) {
        for (int i = 0; i < batches; ++i) {
            max_scores[i] = 0;
        }
        pthread_mutex_unlock(&g_lock);
        return 0;
    }

    uint64_t groups =
        (count + LOCAL_SIZE * MD5FP_VULKAN_UNROLL - 1) /
        (LOCAL_SIZE * MD5FP_VULKAN_UNROLL);
    if (ensure_resources_locked(count, groups) != 0) {
        pthread_mutex_unlock(&g_lock);
        return -1;
    }

    VK_TRY_UNLOCK(vkResetFences(g_ctx.device, 1, &g_ctx.fence));
    VK_TRY_UNLOCK(vkResetCommandBuffer(g_ctx.command_buffer, 0));

    VkCommandBufferBeginInfo begin_info;
    memset(&begin_info, 0, sizeof(begin_info));
    begin_info.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
    begin_info.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
    VK_TRY_UNLOCK(vkBeginCommandBuffer(g_ctx.command_buffer, &begin_info));

    vkCmdBindPipeline(g_ctx.command_buffer, VK_PIPELINE_BIND_POINT_COMPUTE,
                      g_ctx.pipeline);

    for (int i = 0; i < batches; ++i) {
        vkCmdBindDescriptorSets(g_ctx.command_buffer,
                                VK_PIPELINE_BIND_POINT_COMPUTE,
                                g_ctx.pipeline_layout, 0, 1,
                                &g_ctx.descriptor_set[i], 0, NULL);

        uint64_t add = (uint64_t)i * count;
        uint64_t batch_lo = start_lo + add;
        uint64_t batch_hi = start_hi + ((batch_lo < start_lo) ? 1 : 0);

        struct {
            uint64_t start_hi;
            uint64_t start_lo;
            uint64_t seed;
            uint32_t mode;
            uint32_t count;
        } push;
        memset(&push, 0, sizeof(push));
        push.start_hi = batch_hi;
        push.start_lo = batch_lo;
        push.seed = seed;
        push.mode = (uint32_t)mode;
        push.count = (uint32_t)count;
        vkCmdPushConstants(g_ctx.command_buffer, g_ctx.pipeline_layout,
                           VK_SHADER_STAGE_COMPUTE_BIT, 0, sizeof(push),
                           &push);
        vkCmdDispatch(g_ctx.command_buffer, (uint32_t)groups, 1, 1);
    }

    VkMemoryBarrier barrier;
    memset(&barrier, 0, sizeof(barrier));
    barrier.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER;
    barrier.srcAccessMask = VK_ACCESS_SHADER_WRITE_BIT;
    barrier.dstAccessMask = VK_ACCESS_HOST_READ_BIT;
    vkCmdPipelineBarrier(g_ctx.command_buffer,
                         VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                         VK_PIPELINE_STAGE_HOST_BIT, 0, 1, &barrier, 0, NULL,
                         0, NULL);
    VK_TRY_UNLOCK(vkEndCommandBuffer(g_ctx.command_buffer));

    VkSubmitInfo submit;
    memset(&submit, 0, sizeof(submit));
    submit.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
    submit.commandBufferCount = 1;
    submit.pCommandBuffers = &g_ctx.command_buffer;
    VK_TRY_UNLOCK(vkQueueSubmit(g_ctx.queue, 1, &submit, g_ctx.fence));
    VK_TRY_UNLOCK(vkWaitForFences(g_ctx.device, 1, &g_ctx.fence, VK_TRUE,
                                  UINT64_MAX));

    for (int i = 0; i < batches; ++i) {
        uint32_t *values = (uint32_t *)g_ctx.group_map[i];
        uint32_t best = 0;
        for (uint64_t g = 0; g < groups; ++g) {
            if (values[g] > best) {
                best = values[g];
            }
        }
        max_scores[i] = (int)best;
        g_ctx.cached_count[i] = count;
    }
    pthread_mutex_unlock(&g_lock);
    return 0;
}

int md5fp_vulkan_run(uint64_t start_hi, uint64_t start_lo, uint64_t seed,
                     int mode, uint64_t count, int *max_score) {
    int value = 0;
    int status = md5fp_vulkan_run_many(start_hi, start_lo, seed, mode, count,
                                       1, &value);
    if (status == 0 && max_score) {
        *max_score = value;
    }
    return status;
}

int md5fp_vulkan_read_scores_slot(int slot, uint8_t *out, uint64_t count) {
    if (!out) {
        return -1;
    }
    pthread_mutex_lock(&g_lock);
    if (!g_ctx.initialized || slot < 0 || slot >= MAX_SLOTS ||
        count > g_ctx.scores_capacity[slot] ||
        count > g_ctx.cached_count[slot]) {
        set_error("score buffer not ready for requested slot/count");
        pthread_mutex_unlock(&g_lock);
        return -1;
    }
    memcpy(out, g_ctx.scores_map[slot], (size_t)count);
    pthread_mutex_unlock(&g_lock);
    return 0;
}

int md5fp_vulkan_read_scores(uint8_t *out, uint64_t count) {
    return md5fp_vulkan_read_scores_slot(0, out, count);
}
