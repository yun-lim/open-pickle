# Open Pickle Android ProGuard 규칙 (Week 1: 릴리스 난독화는 아직 끔)
# kotlinx.serialization
-keepattributes *Annotation*, InnerClasses
-dontnote kotlinx.serialization.**
-keepclassmembers class com.openpickle.app.data.** {
    *** Companion;
}
-keepclasseswithmembers class com.openpickle.app.data.** {
    kotlinx.serialization.KSerializer serializer(...);
}
# OkHttp
-dontwarn okhttp3.**
-dontwarn okio.**
