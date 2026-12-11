# Hardened Offline Gradle Test Runner Image for DevPilot AI SandboxManager
# Base image pinned to verified gradle:8.8-jdk21-alpine SHA-256 digest (linux/amd64)
FROM gradle:8.8-jdk21-alpine@sha256:77c9c2b3386870f175c0350b19607d488f7578d0c5efdc20d37b0f5fd1376691

USER root

COPY gradle/seed.gradle /tmp/seed/build.gradle
COPY common/SeedTest.java /tmp/seed/src/test/java/SeedTest.java

# Pre-seed Gradle dependency cache into immutable /opt/gradle-cache
RUN mkdir -p /opt/gradle-cache /opt/gradle/init.d \
    && gradle -p /tmp/seed --no-daemon --gradle-user-home /opt/gradle-cache test \
    && find /opt/gradle-cache -name "*.lock" -delete \
    && chmod -R a+rX /opt/gradle-cache \
    && rm -rf /tmp/seed /tmp/gradle-build

COPY gradle/devpilot.gradle /opt/gradle/init.d/devpilot.gradle
RUN chmod 644 /opt/gradle/init.d/devpilot.gradle

ENV HOME=/tmp \
    GRADLE_USER_HOME=/tmp/.gradle \
    GRADLE_RO_DEP_CACHE=/opt/gradle-cache/caches \
    JAVA_TOOL_OPTIONS="-XX:ActiveProcessorCount=1 -XX:CICompilerCount=2 -XX:+UseSerialGC -Xmx192m" \
    GRADLE_OPTS="-Duser.home=/tmp -Dorg.gradle.daemon=false -Dorg.gradle.welcome=never -Dorg.gradle.workers.max=1 --add-opens=java.base/java.util=ALL-UNNAMED --add-opens=java.base/java.lang=ALL-UNNAMED --add-opens=java.base/java.lang.invoke=ALL-UNNAMED --add-opens=java.prefs/java.util.prefs=ALL-UNNAMED --add-opens=java.base/java.nio.charset=ALL-UNNAMED --add-opens=java.base/java.net=ALL-UNNAMED --add-opens=java.base/java.util.concurrent.atomic=ALL-UNNAMED -XX:MaxMetaspaceSize=384m -XX:+HeapDumpOnOutOfMemoryError -Xms256m -Xmx512m -Dfile.encoding=UTF-8 -Duser.country=US -Duser.language=en -Duser.variant"

WORKDIR /workspace
USER 65534:65534
