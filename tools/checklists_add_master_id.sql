-- Links every new checklist to the master (and with it the category/bar) it was created from.
-- Until now checklists only stored the master's name, which is the same for every bar
-- ("Dienstbeginn", "Dienstende"), so the bars shared their open checklists.
--
-- Run this BEFORE deploying the server version that writes chk_master_id.
-- The column is nullable: existing checklists keep NULL (their bar cannot be determined
-- afterwards) and are still found by name, as before. The old server version keeps working.
-- No foreign key on purpose: deleting a master must stay possible while checklists exist.

USE [wiffzack]
GO

IF COL_LENGTH('dbo.checklists', 'chk_master_id') IS NULL
    ALTER TABLE [dbo].[checklists] ADD [chk_master_id] [int] NULL
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_checklists_master_id_datum'
               AND object_id = OBJECT_ID('dbo.checklists'))
    CREATE NONCLUSTERED INDEX [IX_checklists_master_id_datum]
        ON [dbo].[checklists] ([chk_master_id], [chk_datum])
GO
