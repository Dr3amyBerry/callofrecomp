/* libshaders.so: what a shader helper process runs (ShaderHelper.java). */
#include <jni.h>
#include <android/log.h>
#include "../tools/recomp/runtime/shader_jobs.h"

JNIEXPORT void JNICALL Java_org_callofrecomp_ShaderHelper_compile(JNIEnv *env, jclass cls, jstring path) {
    (void)cls;
    const char *text = (*env)->GetStringUTFChars(env, path, NULL);
    if (!text) return;
    __android_log_print(ANDROID_LOG_INFO, "CallofRecomp", "shader helper: %d programs", shader_jobs_help(text));
    (*env)->ReleaseStringUTFChars(env, path, text);
}
