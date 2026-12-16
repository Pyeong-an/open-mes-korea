defmodule OpenMes.Repo.Migrations.CreateFactoryLabMaintenance do
  use Ecto.Migration

  def change do
    create table(:factory_lab_maintenance, primary_key: false) do
      add :seq, :bigserial, primary_key: true
      add :run_id, :string, null: false
      add :equipment_id, :string, null: false
      add :lane, :integer, null: false
      add :event_id, :string, null: false
      add :revision, :integer, null: false
      add :tick, :bigint, null: false
      add :status, :string, null: false
      add :sha256, :string, null: false
      add :body, :text, null: false
      add :received_at, :utc_datetime_usec, default: fragment("timezone('UTC', now())"), null: false
    end

    create unique_index(:factory_lab_maintenance, [:run_id, :equipment_id, :lane, :event_id, :revision],
             name: :lab_maintenance_identity
           )

    create index(:factory_lab_maintenance, [:run_id, :seq])
  end
end
