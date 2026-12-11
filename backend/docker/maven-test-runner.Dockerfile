# Hardened Offline Maven Test Runner Image for DevPilot AI SandboxManager
# Base image pinned to verified maven:3.9.8-eclipse-temurin-21-alpine SHA-256 digest (linux/amd64)
FROM maven:3.9.8-eclipse-temurin-21-alpine@sha256:1a31b9e369cdd05d6a788858abd54e9cee3cd26863ca987e4d65d8262f43cc1d

COPY maven/ReadonlyBuildDirExtension.java /tmp/ext/devpilot/maven/ReadonlyBuildDirExtension.java
COPY maven/seed-pom.xml /tmp/seed/pom.xml
COPY common/SeedTest.java /tmp/seed/src/test/java/SeedTest.java

# Compile the Maven Core Extension (redirects target/ to /tmp/maven-target)
# and pre-seed /opt/maven-repo by executing a real build + test run.
RUN mkdir -p /tmp/ext/META-INF/sisu /opt/maven-repo \
    && printf "devpilot.maven.ReadonlyBuildDirExtension\n" > /tmp/ext/META-INF/sisu/javax.inject.Named \
    && javac -cp "/usr/share/maven/lib/*:/usr/share/maven/boot/*" /tmp/ext/devpilot/maven/ReadonlyBuildDirExtension.java \
    && jar cf /usr/share/maven/lib/ext/devpilot-readonly-ext.jar -C /tmp/ext . \
    && chmod 644 /usr/share/maven/lib/ext/devpilot-readonly-ext.jar \
    && mvn -f /tmp/seed/pom.xml -B -Dmaven.repo.local=/opt/maven-repo test \
    && chmod -R a+rX /opt/maven-repo \
    && rm -rf /tmp/ext /tmp/seed /tmp/maven-target /root/.m2

COPY maven/settings.xml /usr/share/maven/conf/settings.xml
RUN chmod 644 /usr/share/maven/conf/settings.xml

ENV HOME=/tmp \
    MAVEN_CONFIG=/tmp/.m2 \
    MAVEN_ARGS="-o" \
    MAVEN_OPTS="-Duser.home=/tmp -Dmaven.repo.local=/opt/maven-repo"

WORKDIR /workspace

ENTRYPOINT []
USER 65534:65534
