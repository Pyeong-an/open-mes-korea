defmodule OpenMes.Repo.Migrations.CreateFactoryLabRecords do
  use Ecto.Migration

  def change do
    create table(:factory_lab_frames, primary_key: false) do
      add :run_id, :string, primary_key: true
      add :tick, :bigint, primary_key: true
      add :sha256, :string, null: false
    end

    create table(:factory_lab_traces, primary_key: false) do
      add :run_id, :string, primary_key: true
      add :sha256, :string, null: false
      add :report, :map, null: false
      add :operations, {:array, :string}, null: false
    end
  end
end
