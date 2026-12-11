package devpilot.maven;

import javax.inject.Named;
import javax.inject.Singleton;
import org.apache.maven.AbstractMavenLifecycleParticipant;
import org.apache.maven.MavenExecutionException;
import org.apache.maven.execution.MavenSession;
import org.apache.maven.project.MavenProject;

@Named("devpilot-readonly")
@Singleton
public class ReadonlyBuildDirExtension extends AbstractMavenLifecycleParticipant {
    @Override
    public void afterProjectsRead(MavenSession session) throws MavenExecutionException {
        if (session == null || session.getProjects() == null) {
            return;
        }
        for (MavenProject project : session.getProjects()) {
            String id = project.getArtifactId() != null ? project.getArtifactId() : "app";
            String safeId = id.replaceAll("[^a-zA-Z0-9._-]", "_");
            String targetDir = "/tmp/maven-target/" + safeId;
            project.getBuild().setDirectory(targetDir);
            project.getBuild().setOutputDirectory(targetDir + "/classes");
            project.getBuild().setTestOutputDirectory(targetDir + "/test-classes");
        }
    }
}
