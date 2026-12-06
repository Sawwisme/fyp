import 'package:flutter/material.dart';

import '../services/api_client.dart';
import '../services/pet_service.dart';
import 'pet_form.dart';
import 'medical_history.dart';

class PetDetailScreen extends StatefulWidget {
  final int petId;
  final PetService service;

  const PetDetailScreen({
    super.key,
    required this.petId,
    required this.service,
  });

  @override
  State<PetDetailScreen> createState() => _PetDetailScreenState();
}

class _PetDetailScreenState extends State<PetDetailScreen> {
  late Future<Map<String, dynamic>> _petFuture;
  bool _saving = false;

  @override
  void initState() {
    super.initState();
    _petFuture = widget.service.getPet(widget.petId);
  }

  void _reload() {
    setState(() {
      _petFuture = widget.service.getPet(widget.petId);
    });
  }

  Future<void> _editPet(Map<String, dynamic> pet) async {
    final saved = await Navigator.of(context).push<bool>(
      MaterialPageRoute(
        builder: (_) => PetFormScreen(service: widget.service, initialPet: pet),
      ),
    );

    if (!mounted || saved != true) return;
    _reload();
  }

  Future<void> _changeLifecycle(Map<String, dynamic> pet, String action) async {
    if (_saving) return;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text('$action ${pet['pet_name']}?'),
        content: Text(
          action == 'Delete permanently'
              ? 'This cannot be undone. Only pets without any linked records can be deleted. Pets with history can be archived instead.'
              : action == 'Archive'
              ? 'Medical history will be kept. This pet will be hidden from new bookings and scans. You can restore it later.'
              : 'This pet will be available for new bookings and scans again.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: Text(action),
          ),
        ],
      ),
    );
    if (!mounted || confirmed != true) return;
    setState(() => _saving = true);
    try {
      if (action == 'Delete permanently') {
        await widget.service.deleteUnusedPet(widget.petId);
      } else {
        await widget.service.setArchived(widget.petId, action == 'Archive');
      }
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            action == 'Delete permanently'
                ? 'Pet deleted.'
                : action == 'Archive'
                ? 'Pet archived.'
                : 'Pet restored.',
          ),
        ),
      );
      Navigator.of(context).pop();
    } catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            error is ApiException
                ? error.message
                : 'Unable to update this pet. Please retry.',
          ),
        ),
      );
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Widget _detail(String label, dynamic value, {String suffix = ''}) {
    final text = value?.toString().trim();

    return Card(
      child: ListTile(
        title: Text(label),
        subtitle: Text(
          text == null || text.isEmpty ? 'Not provided' : '$text$suffix',
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Pet profile')),
      body: FutureBuilder<Map<String, dynamic>>(
        future: _petFuture,
        builder: (context, snapshot) {
          if (snapshot.connectionState != ConnectionState.done) {
            return const Center(child: CircularProgressIndicator());
          }

          if (snapshot.hasError) {
            final error = snapshot.error;
            final message = error is ApiException
                ? error.message
                : 'Unable to load your pet. Please retry.';

            return Center(
              child: Padding(
                padding: const EdgeInsets.all(24),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(message, textAlign: TextAlign.center),
                    const SizedBox(height: 16),
                    FilledButton(
                      onPressed: _reload,
                      child: const Text('Retry'),
                    ),
                  ],
                ),
              ),
            );
          }

          final pet = snapshot.data!;

          return ListView(
            padding: const EdgeInsets.all(16),
            children: [
              const Icon(Icons.pets, size: 64),
              const SizedBox(height: 16),
              Text(
                pet['pet_name'] as String,
                textAlign: TextAlign.center,
                style: Theme.of(context).textTheme.headlineMedium,
              ),
              const SizedBox(height: 24),
              if (pet['is_archived'] == true)
                const Chip(label: Text('Archived pet • history preserved')),
              _detail('Species', pet['species']),
              _detail('Breed', pet['breed']),
              _detail('Gender', pet['gender']),
              _detail('Date of birth', pet['date_of_birth']),
              _detail('Weight', pet['weight'], suffix: ' kg'),
              _detail('Colour', pet['colour']),
              _detail(
                'Existing dental condition',
                pet['existing_dental_condition'],
              ),
              _detail('Notes', pet['notes']),
              OutlinedButton.icon(
                onPressed: () {
                  Navigator.of(context).push(
                    MaterialPageRoute(
                      builder: (_) => MedicalHistoryScreen(
                        petId: widget.petId,
                        petName: pet['pet_name'] as String,
                        service: widget.service,
                      ),
                    ),
                  );
                },
                icon: const Icon(Icons.medical_information_outlined),
                label: const Text('Medical History'),
              ),
              const SizedBox(height: 12),
              const SizedBox(height: 16),
              FilledButton.icon(
                onPressed: _saving || pet['is_archived'] == true
                    ? null
                    : () => _editPet(pet),
                icon: const Icon(Icons.edit),
                label: const Text('Edit pet'),
              ),
              const SizedBox(height: 12),
              OutlinedButton.icon(
                onPressed: _saving
                    ? null
                    : () => _changeLifecycle(
                        pet,
                        pet['is_archived'] == true ? 'Restore' : 'Archive',
                      ),
                icon: Icon(
                  pet['is_archived'] == true
                      ? Icons.unarchive_outlined
                      : Icons.archive_outlined,
                ),
                label: Text(
                  pet['is_archived'] == true ? 'Restore pet' : 'Archive pet',
                ),
              ),
              TextButton.icon(
                onPressed: _saving
                    ? null
                    : () => _changeLifecycle(pet, 'Delete permanently'),
                icon: const Icon(Icons.delete_outline),
                label: const Text('Delete permanently (unused pets only)'),
                style: TextButton.styleFrom(
                  foregroundColor: Theme.of(context).colorScheme.error,
                ),
              ),
            ],
          );
        },
      ),
    );
  }
}
