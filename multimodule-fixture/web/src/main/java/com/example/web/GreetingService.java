package com.example.web;

import com.example.domain.Greeting;
import com.example.domain.GreetingRepository;
import org.springframework.stereotype.Service;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;

/**
 * Service layer for greeting operations.
 *
 * Stereotype: @Service — must be recognised by the scanner and stored as
 * stereotype="service" on the ClassNode (FR-002).
 *
 * Cross-module dependency: GreetingRepository is declared in the domain module.
 * Any call from this class to a GreetingRepository method produces a cross-module
 * INVOKES edge in the graph, which T059 asserts.
 *
 * Method classification breakdown (for enrichment and trivial-detection tests):
 *
 *   getAllGreetings()        — single-statement delegate → trivial (skip enrichment)
 *   findById(Long)          — single-statement delegate → trivial (skip enrichment)
 *   save(Greeting)          — conditional + timestamp logic → non-trivial (enrich)
 *   searchByKeyword(String) — null-check + stream pipeline → non-trivial (enrich)
 *   createWithTimestamp(String) — builder + save → non-trivial (enrich)
 *   countAll()              — single-statement delegate → trivial (skip enrichment)
 */
@Service
public class GreetingService {

    private final GreetingRepository greetingRepository;

    public GreetingService(GreetingRepository greetingRepository) {
        this.greetingRepository = greetingRepository;
    }

    /** Retrieve all greetings. Single-statement delegate — expected to be trivial. */
    public List<Greeting> getAllGreetings() {
        return greetingRepository.findAll();
    }

    /** Look up a single greeting by primary key. Single-statement delegate — trivial. */
    public Optional<Greeting> findById(Long id) {
        return greetingRepository.findById(id);
    }

    /**
     * Persist a greeting, setting createdAt to now if the caller omitted it.
     * Contains a conditional branch — non-trivial, will be enriched.
     */
    public Greeting save(Greeting greeting) {
        if (greeting.getCreatedAt() == null) {
            greeting.setCreatedAt(LocalDateTime.now());
        }
        return greetingRepository.save(greeting);
    }

    /**
     * Search for greetings whose message contains the given keyword.
     * Validates input and delegates to the repository query.
     * Null/blank guard + early-return logic — non-trivial, will be enriched.
     */
    public List<Greeting> searchByKeyword(String keyword) {
        if (keyword == null || keyword.isBlank()) {
            return List.of();
        }
        return greetingRepository.findByMessageContaining(keyword.trim());
    }

    /**
     * Create a new Greeting with the given message and stamp it with the current time.
     * Uses the Lombok-generated builder on Greeting — non-trivial business operation.
     */
    public Greeting createWithTimestamp(String message) {
        if (message == null || message.isBlank()) {
            throw new IllegalArgumentException("Greeting message must not be blank");
        }
        Greeting greeting = Greeting.builder()
                .message(message.trim())
                .createdAt(LocalDateTime.now())
                .build();
        return greetingRepository.save(greeting);
    }

    /**
     * Return the total number of greetings in the store.
     * Single-statement delegate — trivial, will be skipped during enrichment.
     */
    public long countAll() {
        return greetingRepository.count();
    }
}
