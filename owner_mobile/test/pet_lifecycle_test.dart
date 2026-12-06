import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:owner_mobile/screens/pets.dart';
import 'package:owner_mobile/screens/pet_detail.dart';
import 'package:owner_mobile/services/api_client.dart';
import 'package:owner_mobile/services/pet_service.dart';
import 'package:owner_mobile/services/token_storage.dart';

class LifecyclePets extends PetService {
  LifecyclePets() : super(ApiClient(tokenStorage: TokenStorage()));
  bool archived = false;
  int changes = 0;
  bool requestedArchived = false;

  Map<String, dynamic> get pet => {
    'pet_id': 1, 'pet_name': 'Kopi', 'species': 'cat', 'is_archived': archived,
  };

  @override
  Future<Map<String, dynamic>> getPet(int petId) async => pet;

  @override
  Future<List<Map<String, dynamic>>> getPets({int offset = 0, int limit = 20, bool archived = false}) async {
    requestedArchived = archived;
    return archived == this.archived ? [pet] : [];
  }

  @override
  Future<void> setArchived(int petId, bool archived) async {
    changes++;
    this.archived = archived;
  }
}

void main() {
  testWidgets('Archived tab requests the archived list', (tester) async {
    final service = LifecyclePets();
    await tester.pumpWidget(MaterialApp(home: PetsScreen(service: service)));
    await tester.pumpAndSettle();
    expect(find.text('Kopi'), findsOneWidget);
    await tester.tap(find.text('Archived'));
    await tester.pumpAndSettle();
    expect(service.requestedArchived, isTrue);
    expect(find.text('No archived pets.'), findsOneWidget);
  });

  testWidgets('Archive requires confirmation and cancel makes no change', (tester) async {
    final service = LifecyclePets();
    await tester.pumpWidget(MaterialApp(home: PetDetailScreen(petId: 1, service: service)));
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(find.text('Archive pet'), 250);
    await tester.tap(find.text('Archive pet'));
    await tester.pumpAndSettle();
    expect(find.text('Archive Kopi?'), findsOneWidget);
    expect(service.changes, 0);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(service.changes, 0);
    await tester.tap(find.text('Archive pet'));
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(FilledButton, 'Archive'));
    await tester.pumpAndSettle();
    expect(service.changes, 1);
    expect(service.archived, isTrue);
  });

  testWidgets('Archived profile offers restore and disables editing', (tester) async {
    final service = LifecyclePets()..archived = true;
    await tester.pumpWidget(MaterialApp(home: PetDetailScreen(petId: 1, service: service)));
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(find.text('Restore pet'), 250);
    final edit = tester.widget<FilledButton>(find.widgetWithText(FilledButton, 'Edit pet'));
    expect(edit.onPressed, isNull);
    await tester.tap(find.text('Restore pet'));
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(FilledButton, 'Restore'));
    await tester.pumpAndSettle();
    expect(service.changes, 1);
    expect(service.archived, isFalse);
  });
}
