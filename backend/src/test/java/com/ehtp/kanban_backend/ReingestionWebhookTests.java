package com.ehtp.kanban_backend;

import com.ehtp.kanban_backend.dto.DecisionNoteRequestDTO;
import com.ehtp.kanban_backend.dto.ReingestionEventPayloadDTO;
import com.ehtp.kanban_backend.model.*;
import com.ehtp.kanban_backend.repository.*;
import com.ehtp.kanban_backend.service.DecisionNoteService;
import com.ehtp.kanban_backend.service.ReingestionWebhookService;
import com.ehtp.kanban_backend.service.ReingestionWebhookService.ReingestionEventReady;
import com.ehtp.kanban_backend.service.SprintService;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.mock.mockito.SpyBean;
import org.springframework.context.ApplicationEventPublisher;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

@SpringBootTest
class ReingestionWebhookTests {
    @Autowired ApplicationEventPublisher events;
    @Autowired PlatformTransactionManager transactionManager;
    @Autowired ProjetRepository projects;
    @Autowired SprintRepository sprints;
    @Autowired RequirementRepository requirements;
    @Autowired TaskRepository tasks;
    @Autowired UserRepository users;
    @Autowired DecisionNoteService decisionNoteService;
    @Autowired SprintService sprintService;
    @SpyBean ReingestionWebhookService reingestionWebhookService;

    private User owner;
    private Projet project;
    private Sprint activeSprint;
    private Task task;

    @BeforeEach
    void setup() {
        reset(reingestionWebhookService);
        SecurityContextHolder.clearContext();
        projects.deleteAll();
        users.deleteAll();

        owner = users.save(new User("reingest-owner@domain.test", "Reingest Owner", "unused", User.Role.OWNER, 40));
        project = new Projet();
        project.setName("AgileMind Reingest");
        project.setDescription("Project for re-ingestion webhook tests");
        project.setStartDate(LocalDate.now().minusDays(3));
        project.setEndDate(LocalDate.now().plusDays(11));
        project.setStatus(Projet.ProjectStatus.IN_PROGRESS);
        project.setOwner(owner);
        project = projects.save(project);

        activeSprint = new Sprint();
        activeSprint.setProject(project);
        activeSprint.setObjective("Sprint 1 Reingest Verification");
        activeSprint.setStartDate(LocalDate.now().minusDays(2));
        activeSprint.setEndDate(LocalDate.now().plusDays(12));
        activeSprint.setSprintStatus(Sprint.SprintStatus.ACTIVE);
        activeSprint = sprints.save(activeSprint);

        Requirement req = new Requirement();
        req.setTitle("RAG Pipeline");
        req.setProject(project);
        req.setSprint(activeSprint);
        req = requirements.save(req);

        task = new Task();
        task.setTitle("Wire n8n re-ingestion");
        task.setStatus(Task.TaskStatus.DONE);
        task.setEffortPoints(3);
        task.setRequirement(req);
        task.setSprint(activeSprint);
        task = tasks.save(task);

        SecurityContextHolder.getContext().setAuthentication(
                new UsernamePasswordAuthenticationToken(owner.getEmail(), "unused", List.of())
        );
    }

    @Test
    void decisionNoteCreationPublishesReingestionAfterCommit() {
        DecisionNoteRequestDTO dto = new DecisionNoteRequestDTO();
        dto.setWhat("Use post-commit webhook for n8n re-ingestion");
        dto.setWhy("Prevents indexing rolled-back decision notes");

        DecisionNote created = decisionNoteService.createDecisionNote(task.getId(), dto);
        assertNotNull(created);

        ArgumentCaptor<ReingestionEventReady> captor = ArgumentCaptor.forClass(ReingestionEventReady.class);
        verify(reingestionWebhookService, timeout(2000)).sendCommittedReingestion(captor.capture());
        ReingestionEventPayloadDTO payload = captor.getValue().payload();
        assertEquals("DECISION_NOTE_CREATED", payload.eventType());
        assertEquals("DecisionNote", payload.sourceType());
        assertEquals(project.getId(), payload.projectId());
        assertEquals(created.getId(), payload.sourceId());
        assertEquals("Use post-commit webhook for n8n re-ingestion", payload.record().get("what"));
    }

    @Test
    void rolledBackDecisionNoteDoesNotDispatchReingestion() {
        new TransactionTemplate(transactionManager).executeWithoutResult(status -> {
            events.publishEvent(new ReingestionEventReady(new ReingestionEventPayloadDTO(
                    "DECISION_NOTE_CREATED", "DecisionNote", project.getId(), 999L, Map.of("what", "Rolled back")
            )));
            status.setRollbackOnly();
        });
        verify(reingestionWebhookService, after(200).never()).sendCommittedReingestion(any());
    }

    @Test
    void sprintCompletionPublishesSprintReingestionAfterCommit() {
        Sprint completed = sprintService.completeSprint(activeSprint.getSprintId());
        assertEquals(Sprint.SprintStatus.DONE, completed.getSprintStatus());

        ArgumentCaptor<ReingestionEventReady> captor = ArgumentCaptor.forClass(ReingestionEventReady.class);
        verify(reingestionWebhookService, timeout(2000)).sendCommittedReingestion(captor.capture());
        ReingestionEventPayloadDTO payload = captor.getValue().payload();
        assertEquals("SPRINT_CLOSED", payload.eventType());
        assertEquals("Sprint", payload.sourceType());
        assertEquals(project.getId(), payload.projectId());
        assertEquals(activeSprint.getSprintId(), payload.sourceId());
        assertEquals("DONE", payload.record().get("sprint_status"));
    }

    @Test
    void configuredReingestionWebhookPostsAuthenticatedJsonAndHandlesOutagesGracefully() throws Exception {
        AtomicReference<String> receivedToken = new AtomicReference<>();
        AtomicReference<String> receivedBody = new AtomicReference<>();
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/reingest", exchange -> {
            receivedToken.set(exchange.getRequestHeaders().getFirst("X-LevelUP-Webhook-Token"));
            receivedBody.set(new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
            exchange.sendResponseHeaders(200, -1);
            exchange.close();
        });
        server.start();
        String secret = "test-reingest-webhook-secret-32bytes";
        try {
            var service = new ReingestionWebhookService(
                    events,
                    "http://127.0.0.1:" + server.getAddress().getPort() + "/reingest",
                    secret
            );
            var event = new ReingestionEventReady(new ReingestionEventPayloadDTO(
                    "DECISION_NOTE_CREATED", "DecisionNote", 10L, 42L,
                    Map.of("id", 42L, "project_id", 10L, "what", "Adopted Flyway", "why", "Versioned pgvector schema")
            ));
            service.sendCommittedReingestion(event);
            assertEquals(secret, receivedToken.get());
            assertTrue(receivedBody.get().contains("\"sourceType\":\"DecisionNote\""));
            assertTrue(receivedBody.get().contains("\"sourceId\":42"));
        } finally {
            server.stop(0);
        }

        // Unreachable endpoint must never throw back into caller threads
        var unreachableService = new ReingestionWebhookService(events, "http://127.0.0.1:1/unreachable", secret);
        assertDoesNotThrow(() -> unreachableService.sendCommittedReingestion(new ReingestionEventReady(
                new ReingestionEventPayloadDTO("SPRINT_CLOSED", "Sprint", 10L, 5L, Map.of("id", 5L))
        )));
    }
}
